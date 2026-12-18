# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Authentication Service
Business logic for user authentication
"""

import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict

from sqlalchemy import text
from app.core.engine import get_platform_engine, user_scoped_transaction
from app.core.security import (
    hash_password,
    verify_password,
    generate_session_token,
    generate_reset_token,
    generate_verification_token,
    generate_otp_code,
)
from app.core.rate_limiter import (
    pg_count_recent_attempts,
    pg_record_attempt,
    pg_clear_attempts,
)


# ── Per-account brute-force lockout ─────────────────────────────────────────
# Sister defense to the per-IP rate limit (which lives in the login route).
# Per-IP catches scripted attacks from one host; per-account catches
# distributed attacks targeting one user from many IPs (the actual threat
# model for credential-stuffing). Failures count; successes don't.
#
# Limit chosen for usability + safety:
#   5 failures in 15 min = lock for the rest of the window.
#   Real users almost never hit 5 consecutive failures. Attackers do.
_ACCOUNT_LOCKOUT_BUCKET   = "login_failure"
_ACCOUNT_LOCKOUT_LIMIT    = 5
_ACCOUNT_LOCKOUT_WINDOW   = 15 * 60   # seconds


# ── Timing-attack defense ───────────────────────────────────────────────────
# A sentinel bcrypt hash used in authenticate_user when no user matches the
# submitted identifier. Without this, the "no such user" path returns ~80ms
# faster than the "wrong password" path (which runs bcrypt), letting an
# attacker statistically enumerate which emails are registered just by
# measuring login response times.
#
# Computed once at import. The plaintext is irrelevant — verify_password
# against this hash will fail for any caller-supplied password, but it burns
# the same CPU as a real verify against a real hash.
_TIMING_SAFE_DUMMY_HASH = hash_password("not-a-real-password")


class AuthService:
    """Authentication service class"""

    @staticmethod
    def create_user(
        username: str,
        email: str,
        password: str,
        full_name: Optional[str] = None,
        auto_username: bool = False,
    ) -> Dict:
        """
        Create a new user.

        Args:
            username:      Desired username.
            email:         Email address.
            password:      Plain text password.
            full_name:     Optional full name (not stored in current schema).
            auto_username: When True the username was derived from the email,
                           so collisions get a random suffix instead of an error.

        The first account ever created on an instance becomes the admin
        (`NOT EXISTS (SELECT 1 FROM users)`). Nothing is seeded by the schema,
        so a fresh deployment ships no credential at all. Every later signup is
        an ordinary user.

        Raises:
            ValueError: "Username already exists" or "Email already exists"

        ponytail: two signups racing on an empty table can both become admin
        under READ COMMITTED. Only reachable in the seconds before the first
        account exists; add a unique partial index if that ever matters.
        """
        import secrets as _secrets

        engine = get_platform_engine()

        with engine.begin() as conn:
            # ── Email uniqueness ────────────────────────────────────────
            result = conn.execute(
                text("SELECT id FROM users WHERE email = :email"),
                {"email": email.lower()},
            ).fetchone()
            if result:
                raise ValueError("Email already exists")

            # ── Username uniqueness ─────────────────────────────────────
            candidate = username.lower()
            result = conn.execute(
                text("SELECT id FROM users WHERE username = :username"),
                {"username": candidate},
            ).fetchone()

            if result:
                if auto_username:
                    # Silently append a 4-char hex suffix and retry once
                    candidate = f"{candidate[:25]}_{_secrets.token_hex(2)}"
                    result2 = conn.execute(
                        text("SELECT id FROM users WHERE username = :username"),
                        {"username": candidate},
                    ).fetchone()
                    if result2:
                        candidate = f"user_{_secrets.token_hex(4)}"
                else:
                    raise ValueError("Username already exists")
            
            # Hash password
            password_hash = hash_password(password)

            # Insert user
            result = conn.execute(
                text("""
                    INSERT INTO users (username, email, password_hash, is_active, email_verified, is_admin)
                    VALUES (:username, :email, :password_hash, true, false,
                            NOT EXISTS (SELECT 1 FROM users))
                    RETURNING id, username, email, created_at, is_admin
                """),
                {
                    "username": candidate,
                    "email": email.lower(),
                    "password_hash": password_hash,
                },
            ).fetchone()
            
            return {
                "id": result[0],
                "username": result[1],
                "email": result[2],
                "created_at": result[3],
                "is_admin": bool(result[4]),
            }
    
    @staticmethod
    def authenticate_user(email_or_username: str, password: str) -> Optional[Dict]:
        """
        Authenticate user with email/username and password
        
        Args:
            email_or_username: Email address or username
            password: Plain text password
        
        Returns:
            User dictionary if authentication successful, None otherwise
        """
        engine = get_platform_engine()
        identifier_key = email_or_username.lower()

        # ── Lockout check (before any DB lookup) ─────────────────────────
        # If this identifier has hit the failure threshold within the window,
        # short-circuit. We still run bcrypt against the sentinel so the
        # response time matches the "wrong password" path — otherwise a
        # locked vs. unlocked account would be distinguishable by timing.
        # The route returns the same unified "invalid email/username or
        # password" error, so the lockout is invisible to the caller.
        if pg_count_recent_attempts(
            _ACCOUNT_LOCKOUT_BUCKET, identifier_key, _ACCOUNT_LOCKOUT_WINDOW
        ) >= _ACCOUNT_LOCKOUT_LIMIT:
            verify_password(password, _TIMING_SAFE_DUMMY_HASH)
            return None

        with engine.connect() as conn:
            # Get user by email or username
            result = conn.execute(
                text("""
                    SELECT id, username, email, password_hash,
                           is_active, email_verified, created_at
                    FROM users
                    WHERE (email = :identifier OR username = :identifier)
                      AND deleted_at IS NULL
                """),
                {"identifier": identifier_key}
            ).fetchone()

            if not result:
                # No matching user — still run bcrypt against a sentinel hash
                # so total response time matches the "user exists, wrong
                # password" path. Prevents email-enumeration via timing.
                verify_password(password, _TIMING_SAFE_DUMMY_HASH)
                # Record the failure against the identifier the caller TYPED.
                # This means a flood of attempts against a non-existent email
                # still triggers lockout for that email, which is the right
                # behavior — the attacker doesn't get to keep guessing.
                pg_record_attempt(_ACCOUNT_LOCKOUT_BUCKET, identifier_key)
                return None

            # Verify password
            if not verify_password(password, result[3]):
                pg_record_attempt(_ACCOUNT_LOCKOUT_BUCKET, identifier_key)
                return None

            # Check if user is active
            if not result[4]:
                # Inactive account — treat as auth failure. Don't count
                # against lockout (the user can't fix this themselves and
                # we don't want to give attackers a way to lock real users
                # out by spamming their email).
                return None

            # ── Success path ────────────────────────────────────────────
            # Clear the failure counter so the next session starts fresh
            # and a partner / second device using the same account isn't
            # accidentally locked out by past typos.
            pg_clear_attempts(_ACCOUNT_LOCKOUT_BUCKET, identifier_key)

            # Update last login
            with engine.begin() as update_conn:
                update_conn.execute(
                    text("UPDATE users SET last_login_at = NOW() WHERE id = :user_id"),
                    {"user_id": result[0]}
                )

            return {
                "id": result[0],
                "username": result[1],
                "email": result[2],
                "is_active": result[4],
                "is_verified": result[5],
                "created_at": result[6]
            }
    
    @staticmethod
    def create_session(user_id: int, ip_address: str, user_agent: str, remember_me: bool = False) -> str:
        """
        Create a new session for user
        
        Args:
            user_id: User ID
            ip_address: Client IP address
            user_agent: Client user agent
            remember_me: If True, session lasts 30 days; otherwise 24 hours
        
        Returns:
            Session token
        """
        engine = get_platform_engine()
        
        # Generate session token
        session_token = generate_session_token()
        
        # Calculate expiry
        if remember_me:
            expires_at = datetime.now(timezone.utc) + timedelta(days=30)
        else:
            expires_at = datetime.now(timezone.utc) + timedelta(hours=24)
        
        token_hash = hashlib.sha256(session_token.encode()).hexdigest()

        with engine.begin() as conn:
            # Create session — store hash, return raw token to caller for the cookie
            conn.execute(
                text("""
                    INSERT INTO user_sessions (user_id, session_token, ip_address, user_agent, expires_at)
                    VALUES (:user_id, :session_token, :ip_address, :user_agent, :expires_at)
                """),
                {
                    "user_id": user_id,
                    "session_token": token_hash,
                    "ip_address": ip_address,
                    "user_agent": user_agent,
                    "expires_at": expires_at
                }
            )

        return session_token
    
    @staticmethod
    def validate_session(session_token: str, user_agent: str = "") -> Optional[Dict]:
        """
        Validate session token and return user info
        
        Args:
            session_token: Session token from cookie
        
        Returns:
            User dictionary if session valid, None otherwise
        """
        engine = get_platform_engine()

        token_hash = hashlib.sha256(session_token.encode()).hexdigest()

        with engine.connect() as conn:
            result = conn.execute(
                text("""
                    SELECT u.id, u.username, u.email, u.is_active,
                           s.expires_at, s.user_agent, s.last_activity,
                           u.is_admin
                    FROM user_sessions s
                    JOIN users u ON s.user_id = u.id
                    WHERE s.session_token = :session_token
                    AND s.expires_at > NOW()
                    AND u.deleted_at IS NULL
                """),
                {"session_token": token_hash}
            ).fetchone()

        if not result:
            return None
        if not result[3]:
            return None

        # UA binding — reject if stored UA and current UA both exist but differ.
        stored_ua = result[5] or ""
        if stored_ua and user_agent and not hmac.compare_digest(stored_ua, user_agent):
            return None

        # Only update last_activity if it's stale by >5 minutes (reduces write load)
        last_activity = result[6]
        now_utc = datetime.now(timezone.utc)
        if last_activity is None or (now_utc - (last_activity if last_activity.tzinfo else last_activity.replace(tzinfo=timezone.utc))).total_seconds() > 300:
            try:
                with engine.begin() as wconn:
                    wconn.execute(
                        text("UPDATE user_sessions SET last_activity = NOW() WHERE session_token = :session_token"),
                        {"session_token": token_hash}
                    )
            except Exception:
                pass  # non-critical — never fail a page load over an activity update

        return {
            "id": result[0],
            "username": result[1],
            "email": result[2],
            "session_expires": result[4],
            "is_admin": bool(result[7]),
        }
    
    @staticmethod
    def logout(session_token: str) -> bool:
        """
        Logout user by deleting session
        
        Args:
            session_token: Session token to invalidate
        
        Returns:
            True if session deleted, False otherwise
        """
        engine = get_platform_engine()
        
        token_hash = hashlib.sha256(session_token.encode()).hexdigest()

        with engine.begin() as conn:
            result = conn.execute(
                text("DELETE FROM user_sessions WHERE session_token = :session_token"),
                {"session_token": token_hash}
            )

            return result.rowcount > 0

    @staticmethod
    def soft_delete_user(user_id: int) -> bool:
        """
        Soft-delete a user: keep the record (audit trail / api_logs) but block all
        access. Flags deleted_at, deactivates the account, and revokes every token —
        deletes sessions and deactivates API keys. Auth paths reject deleted users.

        Returns True if a live account was deleted, False if not found/already deleted.
        """
        # All three writes (users / user_sessions / api_keys) are scoped to
        # the same user_id, so a single user_scoped_transaction works. RLS on
        # user_sessions + api_keys ensures we can only touch our own rows.
        # users table has no RLS but the WHERE id = :uid filter is the gate.
        with user_scoped_transaction(user_id) as conn:
            res = conn.execute(
                text("""
                    UPDATE users
                    SET deleted_at = NOW(), is_active = FALSE, updated_at = NOW()
                    WHERE id = :uid AND deleted_at IS NULL
                """),
                {"uid": user_id},
            )
            if res.rowcount == 0:
                return False

            # Revoke web sessions (log them out immediately)
            conn.execute(
                text("DELETE FROM user_sessions WHERE user_id = :uid"),
                {"uid": user_id},
            )
            # Revoke API keys (validate_key only accepts is_active = true)
            conn.execute(
                text("""
                    UPDATE api_keys
                    SET is_active = FALSE, revoked_at = NOW(), revoked_reason = 'account deleted'
                    WHERE user_id = :uid AND is_active = TRUE
                """),
                {"uid": user_id},
            )
        return True

    @staticmethod
    def verify_password_for_user(user_id: int, password: str) -> bool:
        """True if `password` matches the (non-deleted) user's current hash."""
        with user_scoped_transaction(user_id) as conn:
            row = conn.execute(
                text("SELECT password_hash FROM users WHERE id = :uid AND deleted_at IS NULL"),
                {"uid": user_id},
            ).fetchone()
        return bool(row) and verify_password(password, row[0])

    @staticmethod
    def _end_all_sessions(conn, user_id: int) -> None:
        """
        End every browser session for this account.

        API keys are deliberately left alone. A key is a machine credential a
        person never types, so a password change says nothing about whether it
        was exposed; revoking one cannot be undone (the raw value is shown once,
        at creation) and would break every running integration for a routine
        rotation. Killing a key is its own action, on the keys page.

        Both password paths route through here so they cannot drift apart: before
        2026-12-11 the reset path deleted sessions and the change path did not.

        Runs on the caller's connection so it commits with the new password.
        """
        conn.execute(
            text("DELETE FROM user_sessions WHERE user_id = :uid"),
            {"uid": user_id},
        )

    @staticmethod
    def update_password(user_id: int, current_password: str, new_password: str) -> tuple[bool, Optional[str]]:
        """
        Change a logged-in user's password. Verifies the current password first.
        Returns (True, None) on success, (False, reason) otherwise. Strength
        validation is the caller's responsibility.
        """
        with user_scoped_transaction(user_id) as conn:
            row = conn.execute(
                text("SELECT password_hash FROM users WHERE id = :uid AND deleted_at IS NULL"),
                {"uid": user_id},
            ).fetchone()
            if not row:
                return False, "Account not found."
            if not verify_password(current_password, row[0]):
                return False, "Current password is incorrect."
            conn.execute(
                text("UPDATE users SET password_hash = :pw, updated_at = NOW() WHERE id = :uid"),
                {"pw": hash_password(new_password), "uid": user_id},
            )
            AuthService._end_all_sessions(conn, user_id)
        return True, None
    
    @staticmethod
    def create_password_reset_token(email: str) -> Optional[tuple]:
        """
        Create password reset token for user.

        Returns:
            (raw_token, otp_code) if user exists, None otherwise.
        """
        engine = get_platform_engine()

        with engine.begin() as conn:
            result = conn.execute(
                text("SELECT id FROM users WHERE email = :email"),
                {"email": email.lower()}
            ).fetchone()

            if not result:
                return None

            user_id = result[0]

            token, expires_at = generate_reset_token()
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            otp = generate_otp_code()

            # Invalidate any prior unused tokens
            conn.execute(
                text("UPDATE password_reset_tokens SET used_at = NOW() WHERE user_id = :uid AND used_at IS NULL"),
                {"uid": user_id}
            )
            conn.execute(
                text("""
                    INSERT INTO password_reset_tokens (user_id, token, otp_code, expires_at)
                    VALUES (:user_id, :token, :otp_code, :expires_at)
                """),
                {"user_id": user_id, "token": token_hash, "otp_code": otp, "expires_at": expires_at}
            )

            return token, otp
    
    @staticmethod
    def reset_password(token: str, new_password: str, otp_code: str = "") -> Optional[int]:
        """
        Reset user password with either a full token or a 6-digit OTP code.

        Returns user_id on success, None on failure.
        """
        engine = get_platform_engine()

        with engine.begin() as conn:
            if otp_code:
                result = conn.execute(
                    text("""
                        SELECT id, user_id FROM password_reset_tokens
                        WHERE otp_code = :otp
                        AND expires_at > NOW()
                        AND used_at IS NULL
                        ORDER BY created_at DESC
                        LIMIT 1
                    """),
                    {"otp": otp_code}
                ).fetchone()
            else:
                token_hash = hashlib.sha256(token.encode()).hexdigest()
                result = conn.execute(
                    text("""
                        SELECT id, user_id FROM password_reset_tokens
                        WHERE token = :token_hash
                        AND expires_at > NOW()
                        AND used_at IS NULL
                    """),
                    {"token_hash": token_hash}
                ).fetchone()

            if not result:
                return None

            row_id, user_id = result[0], result[1]

            conn.execute(
                text("UPDATE users SET password_hash = :pw WHERE id = :uid"),
                {"pw": hash_password(new_password), "uid": user_id}
            )
            conn.execute(
                text("UPDATE password_reset_tokens SET used_at = NOW() WHERE id = :row_id"),
                {"row_id": row_id}
            )
            AuthService._end_all_sessions(conn, user_id)
            return user_id

    @staticmethod
    def get_user_info_by_id(user_id: int) -> Optional[Dict]:
        """Return username and email for a given user ID, or None."""
        engine = get_platform_engine()
        with engine.connect() as conn:
            result = conn.execute(
                text("SELECT username, email FROM users WHERE id = :user_id"),
                {"user_id": user_id}
            ).fetchone()
        return {"username": result[0], "email": result[1]} if result else None
    
    @staticmethod
    def create_email_verification_token(user_id: int) -> str:
        """Create an email verification token for user_id. Returns the raw token."""
        engine = get_platform_engine()
        token, expires_at = generate_verification_token()
        token_hash = hashlib.sha256(token.encode()).hexdigest()

        with engine.begin() as conn:
            # Invalidate any prior unused tokens for this user
            conn.execute(
                text("UPDATE email_verification_tokens SET used_at = NOW() WHERE user_id = :uid AND used_at IS NULL"),
                {"uid": user_id}
            )
            conn.execute(
                text("""
                    INSERT INTO email_verification_tokens (user_id, token, expires_at)
                    VALUES (:user_id, :token, :expires_at)
                """),
                {"user_id": user_id, "token": token_hash, "expires_at": expires_at}
            )
        return token

    @staticmethod
    def verify_email_token(token: str) -> Optional[Dict]:
        """
        Validate a verification token and mark the user's email as verified.
        Returns {"username": ..., "email": ...} on success, None on failure.
        """
        engine = get_platform_engine()
        token_hash = hashlib.sha256(token.encode()).hexdigest()

        with engine.begin() as conn:
            result = conn.execute(
                text("""
                    SELECT evt.user_id, u.username, u.email
                    FROM email_verification_tokens evt
                    JOIN users u ON u.id = evt.user_id
                    WHERE evt.token = :token_hash
                    AND evt.expires_at > NOW()
                    AND evt.used_at IS NULL
                """),
                {"token_hash": token_hash}
            ).fetchone()

            if not result:
                return None

            user_id, username, email = result[0], result[1], result[2]

            conn.execute(
                text("UPDATE users SET email_verified = TRUE WHERE id = :user_id"),
                {"user_id": user_id}
            )
            conn.execute(
                text("UPDATE email_verification_tokens SET used_at = NOW() WHERE token = :token_hash"),
                {"token_hash": token_hash}
            )
        return {"username": username, "email": email}

    @staticmethod
    def get_user_email_by_id(user_id: int) -> Optional[str]:
        """Return the email address for a given user ID, or None."""
        engine = get_platform_engine()
        with engine.connect() as conn:
            result = conn.execute(
                text("SELECT email FROM users WHERE id = :user_id"),
                {"user_id": user_id}
            ).fetchone()
        return result[0] if result else None

    @staticmethod
    def get_user_by_email(email: str) -> Optional[Dict]:
        """Return basic user info for the given email, or None."""
        engine = get_platform_engine()
        with engine.connect() as conn:
            result = conn.execute(
                text("SELECT id, email, email_verified FROM users WHERE email = :email"),
                {"email": email.lower()}
            ).fetchone()
        if not result:
            return None
        return {"id": result[0], "email": result[1], "email_verified": result[2]}

    @staticmethod
    def verify_user_immediately(user_id: int) -> None:
        """Mark email as verified without a token (used when no email service is configured)."""
        engine = get_platform_engine()
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE users SET email_verified = TRUE WHERE id = :user_id"),
                {"user_id": user_id}
            )

    @staticmethod
    def get_user_by_id(user_id: int) -> Optional[Dict]:
        """
        Get user information by ID
        
        Args:
            user_id: User ID
        
        Returns:
            User dictionary if found, None otherwise
        """
        engine = get_platform_engine()
        
        with engine.connect() as conn:
            result = conn.execute(
                text("""
                    SELECT id, username, email, is_active, 
                           email_verified, created_at, last_login_at
                    FROM users
                    WHERE id = :user_id
                """),
                {"user_id": user_id}
            ).fetchone()
            
            if not result:
                return None
            
            return {
                "id": result[0],
                "username": result[1],
                "email": result[2],
                "is_active": result[3],
                "is_verified": result[4],
                "created_at": result[5],
                "last_login": result[6]
            }