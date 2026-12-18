# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Unit test for the login timing-attack defense.

Before: AuthService.authenticate_user returned None immediately when no
user matched the submitted email/username — BEFORE running bcrypt. So
the "no such user" path was ~80ms faster than "user exists, wrong
password" (which always runs bcrypt). An attacker could time login
responses to enumerate which emails are registered.

After: the no-user branch runs verify_password against a sentinel hash
so the work — and the response time — matches the wrong-password path.

This test doesn't try to measure wall-clock time (unreliable in CI).
Instead, it proves the defense is wired by counting verify_password
calls. If a future change reverts the early return, this test fails.
"""
from unittest.mock import patch, MagicMock

from app.services import auth_service as svc


class TestLoginTimingDefense:
    def test_no_user_branch_still_calls_verify_password(self):
        """
        When the DB returns no row, verify_password must STILL be called
        once (against the sentinel hash). If the defense is removed, this
        call count drops to 0 and the test fails.
        """
        # Mock the engine so .connect().execute().fetchone() returns None
        fake_conn = MagicMock()
        fake_conn.__enter__ = MagicMock(return_value=fake_conn)
        fake_conn.__exit__  = MagicMock(return_value=False)
        fake_conn.execute.return_value.fetchone.return_value = None

        fake_engine = MagicMock()
        fake_engine.connect.return_value = fake_conn

        with patch.object(svc, "get_platform_engine", return_value=fake_engine), \
             patch.object(svc, "verify_password", return_value=False) as mock_verify:

            result = svc.AuthService.authenticate_user("ghost@nowhere.test", "anypw")

        assert result is None
        # The defense: verify_password was called once even though no user matched
        assert mock_verify.call_count == 1, (
            "authenticate_user must run bcrypt on the no-user branch to "
            "prevent timing-based email enumeration. If this fails, the "
            "early-return guard was reintroduced — restore the sentinel "
            "verify_password call in app/services/auth_service.py."
        )
        # Sanity: the sentinel hash was the second argument (not a real one)
        called_hash = mock_verify.call_args.args[1]
        assert called_hash == svc._TIMING_SAFE_DUMMY_HASH

    def test_sentinel_hash_is_a_real_passlib_hash(self):
        """The sentinel must be a passlib-recognized hash — otherwise
        verify_password short-circuits and timing-defense becomes a no-op.
        Project uses pbkdf2_sha256, but accept any standard passlib MCF
        prefix so the test survives a future scheme swap."""
        h = svc._TIMING_SAFE_DUMMY_HASH
        assert h.startswith("$") and "$" in h[1:], \
            f"sentinel is not a passlib MCF hash: {h[:20]}..."
        # And the specific known plaintext should verify against it,
        # while anything else should not — proves it's a real, computed hash.
        from app.core.security import verify_password
        assert verify_password("not-a-real-password", h) is True
        assert verify_password("anything-else",       h) is False
