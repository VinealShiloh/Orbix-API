# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Unit test for the signup email-enumeration defense.

Background: POST /auth/signup used to return a 400 with "Email already exists"
when the email was registered, and a 200 verify_email_sent page when it
wasn't. That difference let an attacker probe the endpoint to discover
which emails have OrbixAPI accounts.

The defense: both branches must return the SAME template and status code.
The real account owner learns about the attempted signup via email instead.

This test exercises the route handler directly (no TestClient, no DB) by
patching:
  - AuthService.create_user (raises / returns user dict)
  - send_verification_email + send_signup_attempted_email (no real Resend call)
  - ConnectionService.create_connection (skipped via settings.demo_db_host)
  - pg_rate_limit (always allow)
  - AuthService.create_email_verification_token (returns a stub token)

Then asserts both branches return TemplateResponse with the same status_code
and template_name.
"""
import asyncio
from unittest.mock import patch, MagicMock


def _make_request():
    """Build a minimal stub Request with the attributes our handler touches."""
    req = MagicMock()
    req.client = MagicMock()
    req.client.host = "203.0.113.1"
    req.headers = {}
    # Jinja's TemplateResponse looks for request in the context — it needs to
    # be a real-ish object. Our handler only passes it through to templates.
    return req


def _run(coro):
    """Sync helper to run an async coroutine in a one-shot loop."""
    return asyncio.get_event_loop().run_until_complete(coro) \
        if asyncio.get_event_loop().is_running() is False \
        else asyncio.run(coro)


def _signup_call(create_user_behavior, send_attempted=None, send_verify=None):
    """
    Invoke the signup() handler with the given AuthService.create_user behavior.

    `create_user_behavior` is either:
      - a dict (returned as the new user)
      - an Exception instance (raised)

    Returns the TemplateResponse the handler produced.
    """
    from app.routes import auth as auth_route

    if isinstance(create_user_behavior, Exception):
        create_user_mock = MagicMock(side_effect=create_user_behavior)
    else:
        create_user_mock = MagicMock(return_value=create_user_behavior)

    send_attempted = send_attempted or MagicMock(return_value=True)
    send_verify    = send_verify    or MagicMock(return_value=True)

    with patch.object(auth_route.AuthService, "create_user", create_user_mock), \
         patch.object(auth_route.AuthService, "create_email_verification_token",
                      MagicMock(return_value="stub-token")), \
         patch.object(auth_route, "send_verification_email", send_verify), \
         patch.object(auth_route, "send_signup_attempted_email", send_attempted), \
         patch.object(auth_route, "pg_rate_limit", MagicMock(return_value=True)), \
         patch.object(auth_route.settings, "demo_db_host", ""), \
         patch.object(auth_route.settings, "resend_api_key", "fake-key-for-test"):

        return asyncio.run(auth_route.signup(
            request=_make_request(),
            username=None,
            email="probe@example.com",
            password="ValidPass1",
            confirm_password="ValidPass1",
            full_name=None,
        )), create_user_mock, send_attempted, send_verify


# ─── The actual test ─────────────────────────────────────────────────────

class TestSignupEnumerationDefense:
    def test_existing_email_response_matches_new_email_response(self):
        # Branch A: new email — create_user succeeds
        resp_new, _, attempted_a, verify_a = _signup_call(
            create_user_behavior={"id": 1, "username": "probe", "email": "probe@example.com"}
        )

        # Branch B: existing email — create_user raises "Email already exists"
        resp_existing, _, attempted_b, verify_b = _signup_call(
            create_user_behavior=ValueError("Email already exists")
        )

        # Same HTTP status code — no 400 vs 200 oracle
        assert resp_new.status_code == resp_existing.status_code == 200

        # Same template — no signup.html vs verify_email_sent.html oracle
        assert resp_new.template.name == "auth/verify_email_sent.html"
        assert resp_existing.template.name == "auth/verify_email_sent.html"

        # Email value rendered into both — matches what the caller submitted,
        # so no info leak (it's the email they typed)
        assert resp_new.context["email"]      == "probe@example.com"
        assert resp_existing.context["email"] == "probe@example.com"

        # Out-of-band notification fired ONLY on the existing-email branch
        assert attempted_a.called is False
        assert attempted_b.called is True
        assert attempted_b.call_args.args[0] == "probe@example.com"

        # Verification email fired ONLY on the new-email branch
        assert verify_a.called is True
        assert verify_b.called is False

    def test_email_send_failure_does_not_change_response_shape(self):
        # If Resend is down, the attacker still must not be able to tell.
        failing_sender = MagicMock(side_effect=RuntimeError("Resend 500"))
        resp, _, attempted, _ = _signup_call(
            create_user_behavior=ValueError("Email already exists"),
            send_attempted=failing_sender,
        )
        # Same 200 + template even when the notification couldn't send
        assert resp.status_code == 200
        assert resp.template.name == "auth/verify_email_sent.html"
        assert attempted.called is True

    def test_username_collision_still_returns_400(self):
        # Username conflicts (manual usernames only) are NOT an enumeration leak —
        # they only fire after the email check passes, i.e. the email is new.
        # So this branch should still surface the error honestly.
        resp, _, attempted, _ = _signup_call(
            create_user_behavior=ValueError("Username already exists"),
        )
        assert resp.status_code == 400
        assert resp.template.name == "auth/signup.html"
        # No signup-attempted email sent — the email was new, no account to notify
        assert attempted.called is False
