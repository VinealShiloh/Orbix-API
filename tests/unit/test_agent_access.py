# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
What an agent key can reach, and what it cannot.

The person ticks databases; everything else must be invisible. These tests hold
that line without a database by standing in for the services underneath.
tests/verify.py walks the same path against a real install.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routes import mcp as mcp_route
from app.services import agent_tools
from app.services.agent_service import AgentService

TICKED, UNTICKED = 1, 2
AGENT = {"id": 9, "user_id": 7, "name": "Test agent", "username": "ada",
         "connection_ids": [TICKED]}


def _conn(id_):
    return {"id": id_, "connection_name": f"db{id_}", "db_type": "postgresql",
            "db_type_name": "PostgreSQL", "host": "h", "port": 1, "username": "u",
            "password": "s3cret-pw", "default_database": "d", "is_active": True}


def _api(connection_id, **over):
    return {"id": 1, "user_id": 7, "connection_id": connection_id, "is_active": True,
            "api_name": f"api{connection_id}", "base_path": f"/api/{connection_id}",
            "schema_name": "public", "table_name": "t", "allowed_columns": ["id"], **over}


class FakeDriver:
    def get_schemas(self, *a): return ["public"]
    def get_tables(self, *a): return [{"table_name": "t", "row_count": 3}]
    def get_columns(self, *a):
        table = a[-1]
        return {"columns": [{"name": "id", "type": "int"}, {"name": "bad name", "type": "text"}]
                if table == "t" else []}


@pytest.fixture
def world(monkeypatch):
    """Two databases belonging to the same person. The agent was given one."""
    seen = {"created": [], "recorded": []}
    monkeypatch.setattr(agent_tools.ConnectionService, "get_connection_by_id",
                        lambda cid, uid: _conn(cid))
    monkeypatch.setattr(agent_tools.ConnectionService, "get_user_connections",
                        lambda uid: [_conn(TICKED), _conn(UNTICKED)])
    monkeypatch.setattr(agent_tools, "get_driver", lambda t: FakeDriver())
    svc = agent_tools.APIService
    monkeypatch.setattr(svc, "get_user_apis", lambda uid: [_api(TICKED), _api(UNTICKED)])
    monkeypatch.setattr(svc, "get_api_by_base_path",
                        lambda p: {"/api/1": _api(1), "/api/2": _api(2),
                                   "/api/other": _api(1, user_id=8)}.get(p))
    monkeypatch.setattr(svc, "get_next_version", lambda *a: 1)
    monkeypatch.setattr(svc, "check_api_exists", lambda uid, p: p.endswith("/v1"))

    def create(**kw):
        seen["created"].append(kw)
        return {"api_name": kw["api_name"], "base_path": kw["base_path"]}
    monkeypatch.setattr(svc, "create_api", create)
    monkeypatch.setattr(AgentService, "record",
                        lambda agent, tool, target, ok: seen["recorded"].append((tool, target, ok)))
    monkeypatch.setattr(AgentService, "validate_key",
                        lambda raw: AGENT if raw == "good" else None)
    monkeypatch.setattr(mcp_route, "pg_rate_limit", lambda *a: True)
    return seen


def call(name, **args):
    r = mcp_route.call_tool(AGENT, name, args)
    return r["isError"], r["content"][0]["text"]


def test_the_tool_list_is_exactly_the_seven_that_were_agreed():
    """Adding a power to agents must be a decision, so it has to break a test."""
    assert set(agent_tools.TOOLS) == {"list_data_sources", "list_tables", "list_columns",
                                      "list_apis", "create_api", "fetch_rows", "get_totals"}


# ── The boundary ─────────────────────────────────────────────────────────────

def test_lists_show_only_ticked_databases(world):
    assert [s["source_id"] for s in json.loads(call("list_data_sources")[1])] == [TICKED]
    assert [a["source_id"] for a in json.loads(call("list_apis")[1])] == [TICKED]


@pytest.mark.parametrize("tool,args", [
    ("list_tables", {}),
    ("list_columns", {"schema_name": "public", "table_name": "t"}),
    ("create_api", {"schema_name": "public", "table_name": "t", "columns": ["id"]}),
])
def test_an_unticked_database_looks_exactly_like_one_that_does_not_exist(world, monkeypatch, tool, args):
    unticked = call(tool, source_id=UNTICKED, **args)
    monkeypatch.setattr(agent_tools.ConnectionService, "get_connection_by_id", lambda c, u: None)
    missing = call(tool, source_id=TICKED, **args)
    assert unticked == missing and unticked[0] is True
    assert world["created"] == []


@pytest.mark.parametrize("path", ["/api/2", "/api/other"])
def test_an_api_outside_the_ticked_databases_cannot_be_read(world, monkeypatch, path):
    monkeypatch.setattr(agent_tools, "serve_get", lambda *a: pytest.fail("reached the database"))
    assert call("fetch_rows", path=path) == call("fetch_rows", path="/api/nope")
    assert call("get_totals", path=path, calculate=["count(*)"]) == call("fetch_rows", path="/api/nope")


def test_no_tool_reveals_a_connection_password_or_host(world):
    text = call("list_data_sources")[1] + call("list_tables", source_id=TICKED)[1]
    assert "s3cret-pw" not in text and '"host"' not in text


def test_an_unexpected_failure_does_not_leak_its_message(world, monkeypatch):
    def boom(*a): raise RuntimeError("could not connect to 10.0.0.5 as admin")
    monkeypatch.setattr(FakeDriver, "get_schemas", boom)
    failed, text = call("list_tables", source_id=TICKED)
    assert failed and "10.0.0.5" not in text


# ── Creating ─────────────────────────────────────────────────────────────────

def test_a_created_api_always_needs_a_key_and_is_labelled(world):
    failed, _ = call("create_api", source_id=TICKED, schema_name="public",
                     table_name="t", columns=["id", "id"])
    made = world["created"][0]
    assert not failed
    assert made["auth_type"] == "api_key" and made["enabled_methods"] == ["GET"]
    assert made["allowed_columns"] == ["id"] and made["created_by_agent"] == "Test agent"
    assert made["base_path"] == "/api/ada/t/v2"      # v1 was taken


@pytest.mark.parametrize("over", [
    {"columns": ["nope"]}, {"columns": ["bad name"]}, {"columns": []},
    {"table_name": "ghost"}, {"auth_type": "none"},
])
def test_a_bad_create_request_makes_nothing(world, over):
    args = {"source_id": TICKED, "schema_name": "public", "table_name": "t",
            "columns": ["id"], **over}
    assert call("create_api", **args)[0] is True
    assert world["created"] == []


# ── Fetching ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("args", [
    {"limit": agent_tools.MAX_ROWS + 1}, {"limit": 0}, {"offset": -1},
    {"filters": {"limit": "100000"}}, {"filters": {"per_page": "1000", "page": "1"}},
])
def test_the_row_limit_cannot_be_exceeded_or_smuggled_past(world, monkeypatch, args):
    monkeypatch.setattr(agent_tools, "serve_get", lambda *a: pytest.fail("reached the database"))
    assert call("fetch_rows", path="/api/1", **args)[0] is True


def test_the_activity_log_never_holds_filter_values(world, monkeypatch):
    from starlette.responses import JSONResponse
    monkeypatch.setattr(agent_tools, "serve_get", lambda *a: JSONResponse({"data": []}))
    assert call("fetch_rows", path="/api/1", filters={"id": "private-value"})[0] is False
    assert world["recorded"] == [("fetch_rows", "/api/1", True)]


# ── Keys ─────────────────────────────────────────────────────────────────────

def test_an_api_key_is_not_an_agent_key():
    assert AgentService.validate_key("orbix_abcdefghijklmnop") is None   # no database needed


@pytest.mark.parametrize("name,ids,days", [("", [1], 30), ("a", [], 30), ("a", [1], 0), ("a", [1], 9999)])
def test_a_key_needs_a_name_a_database_and_an_expiry(name, ids, days):
    with pytest.raises(ValueError):
        AgentService.create_key(7, name, ids, days)


# ── The protocol ─────────────────────────────────────────────────────────────

client = TestClient(app)


def rpc(method, params=None, key="good", **headers):
    return client.post("/mcp", headers={"Authorization": f"Bearer {key}", **headers},
                       json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def test_no_valid_key_means_no_answer(world):
    assert rpc("tools/list", key="bad").status_code == 401
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401


def test_a_page_on_another_site_is_refused(world):
    assert rpc("tools/list", Origin="https://evil.example").status_code == 403


def test_handshake_and_discovery(world):
    r = rpc("initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert r["protocolVersion"] == "2025-06-18"
    assert rpc("initialize", {"protocolVersion": "1999-01-01"}).json()["result"]["protocolVersion"] == mcp_route.VERSIONS[0]
    assert rpc("server/discover").json()["error"]["code"] == -32601   # newer clients fall back on this
    assert len(rpc("tools/list").json()["result"]["tools"]) == 7
    note = client.post("/mcp", headers={"Authorization": "Bearer good"},
                       json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert note.status_code == 202


@pytest.mark.parametrize("params", [{"name": "run_sql"}, {"name": "list_apis", "arguments": [1]},
                                    {"name": ["x"]}])
def test_unknown_tools_are_refused(world, params):
    r = rpc("tools/call", params)
    assert r.status_code == 200 and r.json()["error"]["code"] == -32602


def test_calls_over_the_minute_limit_do_not_run(world, monkeypatch):
    monkeypatch.setattr(mcp_route, "pg_rate_limit", lambda *a: False)
    assert rpc("tools/call", {"name": "list_apis"}).json()["result"]["isError"] is True
    assert world["recorded"] == []
