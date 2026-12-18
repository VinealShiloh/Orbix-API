# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Tests for app/core/ssrf_guard.py.

Verifies that user-supplied DB hosts resolving to private/loopback/link-local
addresses are rejected, that public hosts pass, and that the
ORBIX_ALLOW_PRIVATE_DB_HOSTS opt-out disables the guard for self-hosted
deployments that legitimately point at internal DBs.
"""
import pytest

from app.core import ssrf_guard


def _fake_getaddrinfo(ip: str):
    """Build a getaddrinfo() replacement returning a single fixed IP."""
    def _impl(host, port, proto=None, **_):
        return [(0, 0, 0, "", (ip, 0))]
    return _impl


@pytest.fixture(autouse=True)
def _reset_settings_cache(monkeypatch):
    # Settings() reads the process environment AND the .env file on disk.
    # Clearing the variable alone is not enough: a stray .env — one left by a
    # failed `tests/verify.py` run, say — silently turned the guard off and
    # made every rejection test pass vacuously. Read the variable only.
    import os
    monkeypatch.delenv("ORBIX_ALLOW_PRIVATE_DB_HOSTS", raising=False)

    class _EnvOnlySettings:
        @property
        def allow_private_db_hosts(self):
            return os.environ.get("ORBIX_ALLOW_PRIVATE_DB_HOSTS", "").strip().lower() \
                in ("1", "true", "yes", "on")

    monkeypatch.setattr(ssrf_guard, "Settings", _EnvOnlySettings)
    yield


@pytest.mark.parametrize("ip", [
    "127.0.0.1",             # loopback
    "10.0.0.5",              # RFC1918 A
    "172.16.5.5",            # RFC1918 B
    "192.168.1.1",           # RFC1918 C
    "169.254.169.254",       # AWS/Azure/GCP metadata
    "::1",                   # IPv6 loopback
    "fe80::1",               # IPv6 link-local
    "fd00::1",               # IPv6 ULA (private)
])
def test_rejects_blocked_ip(ip, monkeypatch):
    monkeypatch.setattr(ssrf_guard.socket, "getaddrinfo", _fake_getaddrinfo(ip))
    with pytest.raises(ValueError, match="non-public"):
        ssrf_guard.check_db_host("victim.example.com")


@pytest.mark.parametrize("ip", [
    "8.8.8.8",                # Google DNS
    "1.1.1.1",                # Cloudflare DNS
    "52.1.1.1",               # public AWS range
    "2001:4860:4860::8888",   # public IPv6 (Google DNS)
])
def test_accepts_public_ip(ip, monkeypatch):
    monkeypatch.setattr(ssrf_guard.socket, "getaddrinfo", _fake_getaddrinfo(ip))
    # No raise = accepted.
    ssrf_guard.check_db_host("db.example.com")


def test_opt_out_allows_private_ip(monkeypatch):
    monkeypatch.setenv("ORBIX_ALLOW_PRIVATE_DB_HOSTS", "true")
    monkeypatch.setattr(ssrf_guard.socket, "getaddrinfo", _fake_getaddrinfo("10.0.0.5"))
    # Opt-out: does not raise even for RFC1918.
    ssrf_guard.check_db_host("internal.db.local")


def test_empty_host_rejected():
    with pytest.raises(ValueError, match="required"):
        ssrf_guard.check_db_host("")
    with pytest.raises(ValueError, match="required"):
        ssrf_guard.check_db_host("   ")


def test_unresolvable_host_rejected(monkeypatch):
    import socket
    def _boom(*a, **kw):
        raise socket.gaierror(-2, "Name or service not known")
    monkeypatch.setattr(ssrf_guard.socket, "getaddrinfo", _boom)
    with pytest.raises(ValueError, match="Could not resolve"):
        ssrf_guard.check_db_host("no-such-host.invalid")
