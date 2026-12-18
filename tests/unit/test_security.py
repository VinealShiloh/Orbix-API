# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Unit tests for app.core.security — password hashing, encryption, JWT,
API key handling, password strength rules, token generation.

These are the functions a regression in would be catastrophic:
  - Passwords stop verifying → no one can log in
  - Encryption breaks → DB connection passwords can't decrypt → no API calls
  - JWT verify is loose → impersonation
  - API key constant-time compare regresses → timing oracle
  - Password strength rules weaken silently → weaker accounts
"""
import time

import pytest

from app.core.security import (
    hash_password, verify_password,
    encrypt_string, decrypt_string,
    generate_session_token, generate_reset_token, generate_otp_code,
    generate_verification_token, generate_token,
    validate_password_strength,
    generate_api_key, hash_api_key, verify_api_key_hash,
    create_jwt_token, verify_jwt_token,
)


# ─── Password hashing (bcrypt) ──────────────────────────────────────────

class TestPasswordHashing:
    def test_hash_then_verify_succeeds(self):
        h = hash_password("CorrectHorseBatteryStaple1")
        assert verify_password("CorrectHorseBatteryStaple1", h) is True

    def test_verify_rejects_wrong_password(self):
        h = hash_password("CorrectHorseBatteryStaple1")
        assert verify_password("wrong", h) is False
        assert verify_password("CorrectHorseBatteryStaple", h) is False     # missing trailing digit
        assert verify_password("correcthorsebatterystaple1", h) is False    # case-sensitive

    def test_hash_produces_different_output_each_call(self):
        # bcrypt embeds a random salt — same password should hash to different strings
        assert hash_password("samepw") != hash_password("samepw")

    def test_verify_rejects_malformed_hash(self):
        # A truncated/garbage hash must not crash and must return False
        assert verify_password("anything", "not-a-real-hash") is False
        assert verify_password("anything", "") is False


# ─── Fernet symmetric encryption ────────────────────────────────────────

class TestEncryption:
    def test_encrypt_then_decrypt_roundtrip(self):
        secret = "host=db.example.com user=alice pass=hunter2"
        enc = encrypt_string(secret)
        assert enc != secret                     # actually encrypted, not plain
        assert decrypt_string(enc) == secret     # round-trips

    def test_each_encryption_produces_different_ciphertext(self):
        # Fernet uses a random IV; same plaintext should produce different ciphertext
        assert encrypt_string("same") != encrypt_string("same")

    def test_decrypt_rejects_tampered_ciphertext(self):
        enc = encrypt_string("secret")
        # Flip a character in the middle — Fernet's HMAC must reject this
        tampered = enc[:10] + ("A" if enc[10] != "A" else "B") + enc[11:]
        with pytest.raises(Exception):
            decrypt_string(tampered)

    def test_decrypt_rejects_garbage(self):
        with pytest.raises(Exception):
            decrypt_string("not even base64")


# ─── Token / OTP generators ─────────────────────────────────────────────

class TestTokenGenerators:
    def test_generate_session_token_length_and_urlsafety(self):
        tok = generate_session_token()
        assert len(tok) >= 30
        # URL-safe base64: only [A-Za-z0-9_-]
        assert all(c.isalnum() or c in "-_" for c in tok)

    def test_session_tokens_are_unique(self):
        tokens = {generate_session_token() for _ in range(50)}
        assert len(tokens) == 50    # no collisions in 50 tries

    def test_generate_otp_is_six_digits(self):
        for _ in range(20):
            code = generate_otp_code()
            assert len(code) == 6
            assert code.isdigit()

    def test_generate_reset_token_returns_pair(self):
        tok, expires_at = generate_reset_token()
        assert isinstance(tok, str) and len(tok) >= 20
        # expires_at must be a datetime in the future
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).replace(tzinfo=expires_at.tzinfo)
        assert expires_at > now

    def test_generate_verification_token_returns_pair(self):
        tok, expires_at = generate_verification_token()
        assert isinstance(tok, str) and len(tok) >= 20

    def test_generate_token_length_arg(self):
        assert len(generate_token(8))  >= 8
        assert len(generate_token(64)) >= 64


# ─── Password strength rules ────────────────────────────────────────────

class TestPasswordStrength:
    def test_accepts_strong_password(self):
        ok, err = validate_password_strength("CorrectHorse1")
        assert ok is True
        assert err is None

    def test_rejects_too_short(self):
        ok, err = validate_password_strength("Ab1xyz")  # 6 chars
        assert ok is False
        assert "8 characters" in err.lower()

    def test_rejects_no_uppercase(self):
        ok, err = validate_password_strength("longenough1lowercase")
        assert ok is False
        assert "uppercase" in err.lower()

    def test_rejects_no_lowercase(self):
        ok, err = validate_password_strength("LONGENOUGH1UPPER")
        assert ok is False
        assert "lowercase" in err.lower()

    def test_rejects_no_digit(self):
        ok, err = validate_password_strength("NoDigitsHerePlease")
        assert ok is False
        assert "number" in err.lower()

    def test_minimum_passing_password(self):
        # Exactly 8 chars with one of each requirement
        ok, _ = validate_password_strength("Aa1xxxxx")
        assert ok is True


# ─── API key generation + verification ──────────────────────────────────

class TestApiKey:
    def test_generate_api_key_has_orbix_prefix(self):
        k = generate_api_key()
        assert k.startswith("orbix_")
        assert len(k) >= 30          # prefix + meaningful entropy

    def test_hash_then_verify_succeeds(self):
        k = generate_api_key()
        h = hash_api_key(k)
        assert h != k                            # actually hashed
        assert verify_api_key_hash(k, h) is True

    def test_verify_rejects_wrong_key(self):
        h = hash_api_key("orbix_abc")
        assert verify_api_key_hash("orbix_xyz", h) is False

    def test_hash_is_deterministic(self):
        # SHA-256 (or equivalent) — same input always same output
        assert hash_api_key("same") == hash_api_key("same")


# ─── JWT ────────────────────────────────────────────────────────────────

class TestJwt:
    def test_create_then_verify_roundtrip(self):
        tok = create_jwt_token(user_id=42, expires_minutes=5)
        payload = verify_jwt_token(tok)
        assert payload is not None
        assert payload.get("user_id") == 42 or payload.get("sub") == 42 or "42" in str(payload)

    def test_verify_rejects_garbage(self):
        assert verify_jwt_token("not.a.jwt") is None
        assert verify_jwt_token("") is None

    def test_verify_rejects_tampered_token(self):
        tok = create_jwt_token(user_id=1, expires_minutes=5)
        # Flip one char in the signature section (last segment after the last dot)
        head, payload, sig = tok.rsplit(".", 2)
        flipped = ("a" if sig[0] != "a" else "b") + sig[1:]
        tampered = f"{head}.{payload}.{flipped}"
        assert verify_jwt_token(tampered) is None

    def test_verify_rejects_expired_token(self):
        # JWT expiry uses absolute timestamps; pass -1 minutes = already expired
        tok = create_jwt_token(user_id=1, expires_minutes=-1)
        # Tiny pause to make sure clock skew isn't an issue
        time.sleep(0.01)
        assert verify_jwt_token(tok) is None


# ── .env.example must actually boot ──────────────────────────────────────────
# The README's quickstart is `cp .env.example .env && docker compose up`. An
# empty DEMO_DB_PORT= in that file failed int parsing and the app never
# started, so the documented first-run path was broken end to end.

def test_blank_demo_db_port_falls_back_to_default():
    from app.core.config import Settings
    assert Settings(demo_db_port="").demo_db_port == 5432


def test_postgres_urls_name_their_driver():
    """
    SQLAlchemy 2.1 changed the default DBAPI for a bare `postgresql://` URL
    from psycopg2 to psycopg (v3), which this project does not ship. Every
    URL handed to create_engine must name psycopg2 explicitly, or a fresh
    install cannot connect to Postgres at all.
    """
    from sqlalchemy.engine.url import make_url
    from app.core.config import settings
    from app.drivers.postgresql import PostgreSQLDriver

    urls = [
        settings.database_url,
        settings.request_database_url,
        PostgreSQLDriver().build_connection_url(
            "localhost", 5432, "d", "u", "p"
        ),
    ]
    for url in urls:
        assert make_url(url).get_dialect().driver == "psycopg2", url


def test_connection_host_check_honours_the_private_host_optout(monkeypatch):
    """
    The UI's host check and the SSRF guard must not disagree.

    They used to: `_validate_host` was a second copy that ignored
    ORBIX_ALLOW_PRIVATE_DB_HOSTS, so a self-hoster who set the documented flag
    still could not attach a database on their own network. See ISSUES.md,
    2026-12-18.
    """
    import app.core.ssrf_guard as guard
    from app.routes.connections import _validate_host

    class _Settings:
        def __init__(self, allow): self.allow_private_db_hosts = allow

    monkeypatch.setattr(guard, "Settings", lambda: _Settings(False))
    ok, err = _validate_host("127.0.0.1")
    assert not ok and "127.0.0.1" in err, "a private host must be refused by default"

    monkeypatch.setattr(guard, "Settings", lambda: _Settings(True))
    ok, _ = _validate_host("127.0.0.1")
    assert ok, "ORBIX_ALLOW_PRIVATE_DB_HOSTS=true must allow a private host"


def test_unresolvable_host_is_still_refused(monkeypatch):
    """The opt-out must not become a way to reach anything at all."""
    import app.core.ssrf_guard as guard
    from app.routes.connections import _validate_host

    class _Settings:
        allow_private_db_hosts = False

    monkeypatch.setattr(guard, "Settings", lambda: _Settings())
    ok, err = _validate_host("no-such-host.invalid")
    assert not ok and err


def test_ssl_is_required_for_public_hosts_and_skipped_for_private(monkeypatch):
    """
    SSL must follow the resolved address, not the spelling of the hostname.

    The old rule compared against "localhost", "127.0.0.1" and "::1", so a
    self-hosted database at `db` or 192.168.1.50 was treated as public and
    refused for speaking no SSL. See ISSUES.md, 2026-12-18.
    """
    import ipaddress
    import app.core.ssrf_guard as guard
    from app.drivers.postgresql import PostgreSQLDriver

    fake_dns = {
        "localhost": ["127.0.0.1"],
        "db": ["172.22.0.3"],          # docker compose service
        "192.168.1.50": ["192.168.1.50"],
        "pg.internal": ["10.0.0.9"],
        "db.supabase.co": ["104.18.0.1"],   # managed service
        "split.example": ["10.0.0.9", "104.18.0.1"],  # one public address
    }
    monkeypatch.setattr(
        guard, "_resolve",
        lambda h: [ipaddress.ip_address(a) for a in fake_dns[h]],
    )
    d = PostgreSQLDriver()

    def requires_ssl(host):
        return "sslmode=require" in d.build_connection_url(host, 5432, "d", "u", "p")

    for host in ("localhost", "db", "192.168.1.50", "pg.internal"):
        assert not requires_ssl(host), f"{host} is private; SSL must not be forced"

    assert requires_ssl("db.supabase.co"), "a managed service must still require SSL"
    assert requires_ssl("split.example"), "any public address means SSL is required"


def test_unresolvable_host_still_requires_ssl(monkeypatch):
    """If we cannot tell, require SSL. Never fail open."""
    import app.core.ssrf_guard as guard
    from app.drivers.postgresql import PostgreSQLDriver

    def _boom(host):
        raise ValueError("no such host")

    monkeypatch.setattr(guard, "_resolve", _boom)
    url = PostgreSQLDriver().build_connection_url("nope.invalid", 5432, "d", "u", "p")
    assert "sslmode=require" in url
