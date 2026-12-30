# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
A published API answers the same way live and from a snapshot, blames the
request when the request is at fault, and can serialise what databases return.

SQLite stands in for the user's database. tests/verify.py covers Postgres.
"""
import json
import time
from datetime import time as clock, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.core import redis_client
from app.routes import api_proxy
from app.services import scheduler_service

API = {"id": 5, "user_id": 7, "api_name": "People", "schema_name": "main", "table_name": "people",
       "db_type": "postgresql", "default_format": "json", "host": "h", "port": 1, "username": "u",
       "password": "p", "default_database": "d",
       "allowed_columns": ["id", "full_name"], "column_aliases": {"full_name": "name"}}


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with engine.begin() as c:
        c.execute(text("CREATE TABLE people (id INTEGER PRIMARY KEY, full_name TEXT, salary INT)"))
        c.execute(text("INSERT INTO people VALUES (1,'Ann',10),(2,'Bob',20),(3,NULL,30)"))
    monkeypatch.setattr(api_proxy, "_get_engine", lambda api: engine)
    monkeypatch.setattr(api_proxy, "_log_request", lambda *a, **k: None)
    monkeypatch.setattr(redis_client, "get_snapshot", lambda api_id: None)
    monkeypatch.setattr(redis_client, "get_snapshot_meta", lambda api_id: {"refreshed_at": "then"})
    return engine


def get(query="", api=API, record_id=None):
    request = Request({"type": "http", "method": "GET", "path": "/api/p", "headers": [],
                       "query_string": query.encode(), "client": None})
    return api_proxy.serve_get(request, api, record_id, None, time.time())


SNAPSHOT = [{"id": 1, "full_name": "Ann"}, {"id": 2, "full_name": "Bob"}, {"id": 3, "full_name": None}]


@pytest.mark.parametrize("query", ["", "limit=2", "limit=1&offset=1", "page=2&per_page=2", "fields=full_name",
                                   "format=csv", "limit=abc", "limit=-1", "offset=-1", "page=0"])
def test_a_snapshot_answers_exactly_like_a_live_read(db, monkeypatch, query):
    live = get(query)
    monkeypatch.setattr(redis_client, "get_snapshot", lambda api_id: SNAPSHOT)
    cached = get(query)
    assert (cached.status_code, cached.body) == (live.status_code, live.body)
    if live.status_code == 200:
        assert cached.headers["X-Cache"] == "HIT" and "X-Cache" not in live.headers


@pytest.mark.parametrize("query", ["order_by=-id", "id=2"])
def test_sorting_and_filtering_read_live(db, monkeypatch, query):
    """Python cannot reproduce a database's collation or null ordering."""
    monkeypatch.setattr(redis_client, "get_snapshot", lambda api_id: [{"id": 99, "full_name": "stale"}])
    r = get(query)
    assert r.status_code == 200 and "stale" not in r.body.decode() and "X-Cache" not in r.headers


@pytest.mark.parametrize("query", ["nope=1", "order_by=nope", "fields=nope", "id__zzz=1"])
def test_an_unknown_column_is_the_callers_mistake(db, monkeypatch, query):
    # SQLite reads an unknown "name" as a string. It has no such leniency for [name].
    monkeypatch.setattr(type(api_proxy.get_sql_driver("postgresql")), "quote", lambda self, n: f"[{n}]")
    r = get(query, api={**API, "allowed_columns": None, "column_aliases": {}})
    assert r.status_code == 400
    assert "nope" in r.body.decode() or "id__zzz" in r.body.decode()


def test_a_missing_table_is_not_blamed_on_the_caller(db):
    assert get("id=1", api={**API, "table_name": "gone"}).status_code == 500


def test_values_every_database_can_return_are_serialisable():
    row = [float("nan"), float("inf"), Decimal("NaN"), Decimal("1.5"), clock(10, 0), timedelta(days=1),
           UUID(int=1), memoryview(b"\xde\xad"), [Decimal("2.5"), None], {"a": float("nan")}, 9007199254740993, True]
    out = [api_proxy._serialize_value(v) for v in row]
    assert json.loads(json.dumps(out, allow_nan=False)) == [
        None, None, None, 1.5, "10:00:00", "1 day, 0:00:00", "00000000-0000-0000-0000-000000000001",
        "dead", [2.5, None], {"a": None}, 9007199254740993, True]


def test_a_trailing_slash_is_a_list_not_a_blank_record(monkeypatch):
    monkeypatch.setattr(api_proxy.APIService, "get_api_by_base_path", lambda p: API if p == "/api/p" else None)
    assert api_proxy._resolve_api("p/") == (API, None)
    assert api_proxy._resolve_api("p/7") == (API, "7")


def test_a_table_too_big_to_snapshot_is_refused_not_cut(db, monkeypatch):
    from app.core import engine as core_engine, security
    monkeypatch.setattr(core_engine, "get_user_database_engine", lambda *a, **k: db)
    monkeypatch.setattr(security, "decrypt_string", lambda s: "p")
    job = {**API, "encrypted_password": "x"}
    monkeypatch.setattr(scheduler_service, "MAX_SNAPSHOT_ROWS", 3)
    assert scheduler_service._fetch_rows(job) == SNAPSHOT
    monkeypatch.setattr(scheduler_service, "MAX_SNAPSHOT_ROWS", 2)
    with pytest.raises(ValueError, match="read live"):
        scheduler_service._fetch_rows(job)
