# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Unit tests for the per-account brute-force lockout in
AuthService.authenticate_user.

Threat model:
- Per-IP rate limiting (in the login route) catches scripted attacks from
  one host but doesn't help against credential-stuffing from a botnet.
- Per-account lockout catches the inverse: many IPs targeting one user.

Defense:
- 5 failed logins within 15 minutes locks the account for the rest of the
  window. The 6th attempt — even with the correct password — returns None.
- Lockout is silent (no special message) to avoid leaking account existence
  to an attacker probing accounts.
- Successful login clears the counter so a partner / second device using
  the right password isn't penalized by past typos.

These tests patch the rate-limiter helpers and the DB engine so no live
infrastructure is needed.
"""
from unittest.mock import MagicMock, patch

from app.services import auth_service as svc


# ── Fixtures ─────────────────────────────────────────────────────────────

def _row_for_user():
    """A row tuple matching the SELECT in authenticate_user."""
    # id, username, email, password_hash, is_active, email_verified, created_at
    return (42, "alice", "alice@example.com", svc._TIMING_SAFE_DUMMY_HASH, True, True, None)


def _mock_engine(fetchone_result):
    """
    Build a mock SQLAlchemy engine where engine.connect() returns a context
    manager whose .execute().fetchone() yields fetchone_result.
    """
    fake_conn = MagicMock()
    fake_conn.__enter__ = MagicMock(return_value=fake_conn)
    fake_conn.__exit__  = MagicMock(return_value=False)
    fake_conn.execute.return_value.fetchone.return_value = fetchone_result

    # engine.begin() — used by the success path for UPDATE last_login_at
    fake_update_conn = MagicMock()
    fake_update_conn.__enter__ = MagicMock(return_value=fake_update_conn)
    fake_update_conn.__exit__  = MagicMock(return_value=False)

    engine = MagicMock()
    engine.connect.return_value = fake_conn
    engine.begin.return_value   = fake_update_conn
    return engine


# ── The actual tests ─────────────────────────────────────────────────────

class TestAccountLockout:
    """Verifies the lockout gate fires after the configured threshold."""

    def test_locked_account_returns_none_even_with_correct_password(self):
        """
        Even when a real user exists and the password matches, if the
        identifier is past the lockout threshold authenticate_user returns
        None. This is the core defense — attacker can't ride out a
        successful guess after enough failures.
        """
        engine = _mock_engine(_row_for_user())
        with patch.object(svc, "get_platform_engine", return_value=engine), \
             patch.object(svc, "pg_count_recent_attempts",
                          return_value=svc._ACCOUNT_LOCKOUT_LIMIT), \
             patch.object(svc, "pg_record_attempt") as record_mock, \
             patch.object(svc, "pg_clear_attempts") as clear_mock, \
             patch.object(svc, "verify_password", return_value=True) as verify_mock:

            result = svc.AuthService.authenticate_user(
                "alice@example.com", "CorrectPassword1"
            )

        assert result is None, (
            "Locked accounts must return None even when password is correct"
        )
        # Sentinel bcrypt was called to preserve timing parity
        assert verify_mock.call_count == 1
        # Account stayed locked — no record, no clear
        record_mock.assert_not_called()
        clear_mock.assert_not_called()

    def test_under_threshold_correct_password_succeeds(self):
        """Just below the threshold, login still works normally and
        clears the failure counter."""
        engine = _mock_engine(_row_for_user())
        with patch.object(svc, "get_platform_engine", return_value=engine), \
             patch.object(svc, "pg_count_recent_attempts",
                          return_value=svc._ACCOUNT_LOCKOUT_LIMIT - 1), \
             patch.object(svc, "pg_record_attempt") as record_mock, \
             patch.object(svc, "pg_clear_attempts") as clear_mock, \
             patch.object(svc, "verify_password", return_value=True):

            result = svc.AuthService.authenticate_user(
                "alice@example.com", "CorrectPassword1"
            )

        assert result is not None
        assert result["email"] == "alice@example.com"
        # Success clears the counter so future logins start clean
        clear_mock.assert_called_once()
        # No new failure recorded
        record_mock.assert_not_called()


class TestFailureCounting:
    """Verifies that failures (and only failures) are recorded."""

    def test_wrong_password_records_failure(self):
        engine = _mock_engine(_row_for_user())
        with patch.object(svc, "get_platform_engine", return_value=engine), \
             patch.object(svc, "pg_count_recent_attempts", return_value=0), \
             patch.object(svc, "pg_record_attempt") as record_mock, \
             patch.object(svc, "pg_clear_attempts") as clear_mock, \
             patch.object(svc, "verify_password", return_value=False):

            result = svc.AuthService.authenticate_user(
                "alice@example.com", "WrongPassword"
            )

        assert result is None
        record_mock.assert_called_once()
        # Identifier passed to record_attempt is lowercased
        assert record_mock.call_args.args[1] == "alice@example.com"
        clear_mock.assert_not_called()

    def test_no_such_user_records_failure(self):
        """
        An attempt against a non-existent email still records a failure
        for that typed identifier. This means an attacker hammering a
        random address eventually locks "themselves" out for that target,
        preventing infinite guessing. Real user behind that email
        (if ever created) is unaffected — different identifier_key.
        """
        engine = _mock_engine(None)  # no row found
        with patch.object(svc, "get_platform_engine", return_value=engine), \
             patch.object(svc, "pg_count_recent_attempts", return_value=0), \
             patch.object(svc, "pg_record_attempt") as record_mock, \
             patch.object(svc, "verify_password", return_value=False):

            result = svc.AuthService.authenticate_user(
                "ghost@nowhere.test", "anything"
            )

        assert result is None
        record_mock.assert_called_once()
        assert record_mock.call_args.args[1] == "ghost@nowhere.test"

    def test_inactive_user_does_NOT_record_failure(self):
        """
        is_active=False means the account is disabled. We DON'T count
        against lockout — otherwise an attacker could spam an inactive
        email to deny that email any future login if it gets re-activated.
        """
        inactive_row = (42, "alice", "alice@example.com",
                        svc._TIMING_SAFE_DUMMY_HASH, False, True, None)
        engine = _mock_engine(inactive_row)
        with patch.object(svc, "get_platform_engine", return_value=engine), \
             patch.object(svc, "pg_count_recent_attempts", return_value=0), \
             patch.object(svc, "pg_record_attempt") as record_mock, \
             patch.object(svc, "pg_clear_attempts") as clear_mock, \
             patch.object(svc, "verify_password", return_value=True):

            result = svc.AuthService.authenticate_user(
                "alice@example.com", "CorrectPassword1"
            )

        assert result is None
        record_mock.assert_not_called()
        clear_mock.assert_not_called()


class TestLockoutConfig:
    """Sanity checks on the threshold values themselves."""

    def test_threshold_is_reasonable(self):
        # Not so low that a real user with one typo gets locked,
        # not so high that brute force is practical.
        assert 3 <= svc._ACCOUNT_LOCKOUT_LIMIT <= 10
        # Window long enough to slow an attacker, short enough not to be
        # a usability disaster for a legitimate user who forgot their pw.
        assert 5 * 60 <= svc._ACCOUNT_LOCKOUT_WINDOW <= 60 * 60

    def test_bucket_name_does_not_collide_with_existing(self):
        # Existing buckets in the codebase use "login", "signup",
        # "forgot_password". Our bucket name must be distinct so the
        # per-IP and per-account counters don't share rows.
        assert svc._ACCOUNT_LOCKOUT_BUCKET == "login_failure"
