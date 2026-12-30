# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The key form, the login lockout message, and the call shown after publishing."""
from pathlib import Path

import jinja2
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routes import api_keys, auth
from app.services.api_key_service import APIKeyService

ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(api_keys, "require_auth", lambda request: {"id": 7})
    monkeypatch.setattr(APIKeyService, "create_key", lambda uid, name, days: {
        "raw_key": "k", "key_prefix": "k", "name": name, "id": days})
    return TestClient(app)


@pytest.mark.parametrize("body", [{"expires_days": "abc"}, {"expires_days": -5}, {"expires_days": 0},
                                  {"expires_days": 10**9}, {"expires_days": [1]}, {"name": "n" * 256},
                                  {"name": 5}, ["not", "an", "object"]])
def test_a_bad_key_request_is_explained(client, body):
    r = client.post("/api-keys/create", json=body, headers=ORIGIN)
    assert r.status_code == 400 and r.json()["error"]


@pytest.mark.parametrize("body, name, days", [
    ({"name": "a", "expires_days": "30"}, "a", 30), ({"name": "a", "expires_days": None}, "a", None),
    ({"name": "a", "expires_days": ""}, "a", None), ({"name": "  "}, "Unnamed Key", None)])
def test_a_good_key_request_still_works(client, body, name, days):
    r = client.post("/api-keys/create", json=body, headers=ORIGIN).json()
    assert (r["name"], r["id"]) == (name, days)


@pytest.mark.parametrize("locked", [True, False])
def test_a_locked_account_is_told_so(client, monkeypatch, locked):
    monkeypatch.setattr(auth, "pg_rate_limit", lambda *a: True)
    monkeypatch.setattr(auth.AuthService, "authenticate_user", lambda *a: None)
    monkeypatch.setattr(auth.AuthService, "is_locked_out", lambda who: locked, raising=False)
    r = client.post("/auth/login", data={"email": "a@example.test", "password": "x"}, headers=ORIGIN)
    assert ("recovery code" in r.text) is locked
    assert r.status_code == (429 if locked else 400)


@pytest.mark.parametrize("auth_type, shown", [("api_key", 'X-API-Key: YOUR_KEY'), ("jwt", "Authorization: Bearer YOUR_TOKEN"),
                                              ("basic", '-u "orbix:YOUR_KEY"'), ("none", None)])
def test_the_call_shown_after_publishing_carries_its_credential(auth_type, shown):
    source = (Path(__file__).resolve().parents[2] / "app/templates/generator/success.html").read_text()
    pre = source[source.index("<pre>"):source.index("</pre>")]
    out = jinja2.Environment(undefined=jinja2.ChainableUndefined).from_string(pre).render(
        api={"auth_type": auth_type, "base_path": "/api/x"})
    assert (shown in out) if shown else ("-H" not in out and "-u" not in out)
