# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Signup must not reveal which email addresses have an account.

History, because this property changed shape twice:

  Before 2026-12-18 the defense was a matched pair of responses — an existing
  email and a new one both returned the same verify_email_sent page, and the
  real owner was told out-of-band by a "someone tried to sign up" email.

  The recovery-code sprint deleted the mail provider, so that email went, and
  signup now shows a recovery code on success. A probing attempt cannot be
  handed a code (a fake one would be written down and trusted), so the matched
  pair could not survive in that form.

  What replaced it is stronger. One account is enforced by migration 020, and
  the route checks `account_exists()` before it looks at the email, the
  username or anything else from the submission. Every signup after the first
  is refused with the same 403 and the same page, whatever address is tried,
  so there is nothing left to probe for.

These tests pin that: the refusal must not vary with the submission, and it
must not echo any of it back.
"""
import asyncio
import re
from unittest.mock import MagicMock, patch

import pytest

from app.routes import auth as auth_routes


def _request():
    req = MagicMock()
    req.client = MagicMock()
    req.client.host = "203.0.113.1"
    req.headers = {}
    # The base template calls url_for(). A bare MagicMock renders its object
    # id, which differs per instance and would make two identical refusals
    # compare unequal for a reason that has nothing to do with the app.
    req.url_for = lambda *a, **k: "/static/stub"
    return req


def _signup(email, username="someone", password="Str0ng-Passw0rd!"):
    return asyncio.run(
        auth_routes.signup(
            request=_request(),
            username=username,
            email=email,
            password=password,
            confirm_password=password,
            full_name=None,
        )
    )


@pytest.fixture
def _account_exists():
    with patch.object(auth_routes.AuthService, "account_exists", return_value=True), \
         patch.object(auth_routes, "pg_rate_limit", return_value=True):
        yield


def test_refusal_is_identical_for_registered_and_unregistered_emails(_account_exists):
    a = _signup("the-real-owner@example.com")
    b = _signup("a-stranger-probing@example.com")

    assert a.status_code == b.status_code == 403
    assert a.template.name == b.template.name == "auth/signup_closed.html"
    assert a.body == b.body, "the refusal differs between addresses — that is the leak"


def test_refusal_echoes_nothing_from_the_submission(_account_exists):
    marker = "probe-marker-9f3a@example.com"
    body = _signup(marker, username="probe-marker-user").body.decode()

    assert marker not in body
    assert "probe-marker-user" not in body


def test_the_email_is_never_looked_at_when_an_account_exists(_account_exists):
    """
    The check must come first. If the route touched the database for this
    email before refusing, a timing difference would leak what the body does
    not.
    """
    with patch.object(auth_routes.AuthService, "create_user") as create:
        _signup("whoever@example.com")
    create.assert_not_called()


def test_first_signup_still_works_and_returns_a_recovery_code():
    """The refusal must not be so eager that nobody can ever sign up."""
    created = {
        "id": 1, "username": "owner", "email": "owner@example.com",
        "created_at": None, "is_admin": True,
        "recovery_code": "ABCDE-FGHJK-MNPQR-STVWX-YZ012",
    }
    with patch.object(auth_routes.AuthService, "account_exists", return_value=False), \
         patch.object(auth_routes.AuthService, "create_user", return_value=created), \
         patch.object(auth_routes, "pg_rate_limit", return_value=True), \
         patch.object(auth_routes.settings, "demo_db_host", ""):
        resp = _signup("owner@example.com")

    assert resp.template.name == "auth/recovery_code.html"
    assert resp.context["recovery_code"] == created["recovery_code"]
