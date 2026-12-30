# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
API keys that expire, and a rate limit that cannot be talked out of counting.

tests/verify.py proves the same things against a real install.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest
from starlette.requests import Request

from app.core import rate_limiter
from app.core.security import hash_api_key
from app.routes import api_proxy
from app.services import api_key_service
from app.services.api_key_service import APIKeyService

RAW = "orbix_abcdef0123456789"


class FakeEngine:
    """Stands in for the platform engine; keeps the parameters it was given."""
    def __init__(self, row=None):
        self.row, self.calls = row, []

    def begin(self): return self
    connect = begin
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def fetchone(self): return self.row

    def execute(self, sql, params=None):
        self.calls.append(params)
        return self


@pytest.mark.parametrize("days, valid", [(30, True), (-1, False), (None, True)])
def test_a_key_works_until_it_expires(monkeypatch, days, valid):
    # TIMESTAMPTZ columns come back timezone-aware.
    expires = datetime.now(timezone.utc) + timedelta(days=days) if days else None
    engine = FakeEngine((1, 7, "k", expires, 100, hash_api_key(RAW)))
    monkeypatch.setattr(api_key_service, "get_platform_engine", lambda: engine)
    assert bool(APIKeyService.validate_key(RAW)) is valid


def _logged(monkeypatch, query: bytes, client="10.0.0.1"):
    engine = FakeEngine()
    monkeypatch.setattr(api_proxy, "get_platform_engine", lambda: engine)
    request = Request({"type": "http", "method": "GET", "path": "/api/t", "headers": [],
                       "query_string": query, "client": (client, 1)})
    api_proxy._log_request(request, {"id": 1, "user_id": 7}, "GET", 200, 0.0, api_key_id=3)
    return engine.calls[0]


def test_query_parameters_are_logged_as_json(monkeypatch):
    row = _logged(monkeypatch, b"limit=1&name=O'Brien&token=abc")
    assert json.loads(row["query_params"]) == {"limit": "1", "name": "O'Brien", "token": "[REDACTED]"}


def test_a_null_character_cannot_break_the_log(monkeypatch):
    # Postgres refuses \u0000 in JSONB.
    assert json.loads(_logged(monkeypatch, b"x%00=a%00b")["query_params"]) == {"x": "ab"}


def test_a_forged_client_address_cannot_break_the_log(monkeypatch):
    # The image runs uvicorn with --forwarded-allow-ips=*, so this is caller-controlled.
    assert _logged(monkeypatch, b"", client="not-an-address")["ip_address"] is None
    assert _logged(monkeypatch, b"", client="2001:db8::1")["ip_address"] == "2001:db8::1"


def test_the_limit_does_not_depend_on_the_log(monkeypatch):
    seen = []
    monkeypatch.setattr(rate_limiter, "pg_rate_limit", lambda *a: seen.append(a) or False)
    monkeypatch.setattr(rate_limiter, "get_platform_engine", FakeEngine)
    ok, reason = rate_limiter.check_api_key_rate_limit(3, 5)
    assert not ok and reason
    assert seen == [("api_key", "3", 5, 60)]
