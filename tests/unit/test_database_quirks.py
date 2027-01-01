# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Where the supported databases differ, and what each difference once broke.

The real servers are not here. These pin the code that handles them.
"""
import ast
import io
import json
import re
import socket
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pyarrow.parquet as pq
import pytest
from sqlalchemy.exc import DatabaseError, OperationalError

from app.core.config import settings
from app.drivers import get_sql_driver
from app.routes import api_proxy
from tests.unit.test_serve_get import API, db, get  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


def engine_returning(rows, seen=None):
    engine = MagicMock()

    def execute(sql, params=None):
        if seen is not None:
            seen.append((" ".join(str(sql).split()), params))
        return MagicMock(fetchall=lambda: rows, scalar=lambda: rows[0][0] if rows else None)

    engine.connect.return_value.__enter__.return_value.execute.side_effect = execute
    return engine


# ── One slow query must not stop everybody else ─────────────────────────────

@pytest.mark.parametrize("path", [*sorted((ROOT / "app/routes").glob("*.py")), ROOT / "app/main.py"], ids=lambda p: p.name)
def test_no_route_blocks_the_event_loop(path):
    """`async def` with nothing awaited runs its queries on the loop every request shares."""
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.AsyncFunctionDef) and any(
                re.search(r"\b(router|app)\.", ast.unparse(d)) for d in node.decorator_list):
            assert any(isinstance(n, ast.Await) for n in ast.walk(node)), f"{node.name} should be a plain def"


def test_a_query_stopped_by_the_time_limit_says_so(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "query_timeout_seconds", 1e-9)
    r = get("nope=1", api={**API, "allowed_columns": None, "table_name": "missing"})
    assert r.status_code == 504 and "took longer than" in r.body.decode()


# ── MySQL and MariaDB ───────────────────────────────────────────────────────

def test_mysql_keys_are_looked_up_for_one_table():
    seen = []
    assert get_sql_driver("mysql").get_primary_key(engine_returning([("customer_id",)], seen), "shop", "customers") == ["customer_id"]
    sql, params = seen[0]
    assert "table_name = :table" in sql and params == {"schema": "shop", "table": "customers"}


@pytest.fixture
def check():
    return get_sql_driver("rds_mysql").value_checker(
        engine_returning([("id", "INT"), ("active", "tinyint"), ("joined", "date"), ("name", "varchar"), ("price", "decimal")]), "s", "t")


@pytest.mark.parametrize("column,value,sent", [
    ("active", "true", "1"), ("active", "FALSE", "0"), ("active", "1", "1"), ("id", "7", "7"), ("id", "-7", "-7"),
    ("price", "1.5e3", "1.5e3"), ("joined", "2026-01-05", "2026-01-05"), ("joined", "2026-1-5", "2026-1-5"),
    ("name", "abc", "abc"), ("unknown", "x", "x")])
def test_mysql_accepts_a_value_that_fits(check, column, value, sent):
    assert check(column, value) == sent


@pytest.mark.parametrize("column,value", [
    ("id", "abc"), ("id", "7abc"), ("id", "1 OR 1=1"), ("id", "true"), ("id", ""), ("id", "NaN"), ("id", "1_0"),
    ("price", "x"), ("joined", "notadate"), ("active", "yes")])
def test_mysql_would_have_guessed_at_this_value(check, column, value):
    with pytest.raises(ValueError):
        check(column, value)


@pytest.mark.parametrize("query", ["id=abc", "id__in=1,abc", "id__between=1,abc", "id__gt=abc"])
def test_every_filter_is_checked(check, query):
    key, value = query.split("=")
    assert api_proxy._build_where(lambda n: n, {key: value}, "mysql", check_value=check)[2] == api_proxy.BAD_VALUE


def test_a_checked_filter_keeps_its_value(check):
    where, bind, err = api_proxy._build_where(
        lambda n: n, {"active": "true", "id__in": "1, 2", "name": "a, b", "name__like": "x%", "id__isnull": "true"}, "mysql", check_value=check)
    assert err is None and list(bind.values()) == ["1", "1", "2", "a, b", "x%"]


def test_mysql_booleans_and_json_come_back_as_themselves():
    description = [("id", 3, None, 11), ("active", 1, None, 1), ("level", 1, None, 4), ("doc", 245, None, 0)]
    decoders = get_sql_driver("mysql").decoders(SimpleNamespace(cursor=SimpleNamespace(description=description)))
    names = ["id", "active", "level", "doc"]
    assert api_proxy._row_to_dict((1, 1, 1, '{"a": 1}'), names, decoders) == {"id": 1, "active": True, "level": 1, "doc": {"a": 1}}
    assert api_proxy._row_to_dict((1, None, 0, None), names, decoders) == {"id": 1, "active": None, "level": 0, "doc": None}
    assert api_proxy._row_to_dict((1, 5, 0, None), names, decoders)["active"] == 5   # not a boolean after all


# ── ClickHouse ──────────────────────────────────────────────────────────────

def test_every_requirement_is_in_the_file_the_image_installs():
    def names(path):
        lines = (ROOT / path).read_text().splitlines()
        return {re.split(r"[\[<>=~; ]", line)[0].lower().replace("_", "-") for line in lines if line.strip() and line[0] != "#"}
    assert names("requirements.txt") - names("requirements.lock") == set()


@pytest.mark.parametrize("key,expected", [("id", ["id"]), ("b, id", ["b", "id"]), ("`id`", ["id"]), ("toDate(ts), id", []), ("", [])])
def test_clickhouse_primary_key(key, expected):
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.return_value = MagicMock(
        scalar=lambda: key, fetchall=lambda: [("id",), ("b",), ("ts",)])
    assert get_sql_driver("clickhouse").get_primary_key(engine, "s", "t") == expected


@pytest.mark.parametrize("db_type,op", [("postgresql", "ILIKE"), ("supabase", "ILIKE"), ("neon", "ILIKE"), ("rds_postgres", "ILIKE"),
                                        ("cloudsql_postgres", "ILIKE"), ("clickhouse", "ILIKE"), ("mysql", "LIKE"), ("sqlserver", "LIKE")])
def test_ilike_is_used_wherever_it_exists(db_type, op):
    assert api_proxy._build_where(lambda n: n, {"name__ilike": "x"}, db_type)[0] == f" WHERE name {op} :f0"


def test_nested_values_fit_in_parquet_and_csv():
    rows = [{"id": 1, "t": [1, "z"], "m": {"k": "é"}}, {"id": 2, "t": None, "m": {"k": "b"}}]
    table = pq.read_table(io.BytesIO(api_proxy._rows_to_parquet(rows, ["id", "t", "m"]))).to_pylist()
    assert [r["id"] for r in table] == [1, 2] and json.loads(table[0]["t"]) == [1, "z"] and table[1]["t"] is None
    assert '"{""k"": ""é""}"' in api_proxy._rows_to_csv(rows, ["id", "m"]).decode()


# ── Every database words its errors differently ─────────────────────────────

@pytest.mark.parametrize("kind", [OperationalError, DatabaseError])
def test_a_bad_value_is_the_callers_mistake_whatever_the_error_is_called(kind):
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.return_value.keys.return_value = ["id"]
    assert api_proxy._blame_request(kind("q", {}, Exception()), engine, "t", {"id"}, True) == api_proxy.BAD_VALUE
    assert api_proxy._blame_request(kind("q", {}, Exception()), engine, "t", {"id"}, False) is None
    lost = kind("q", {}, Exception(), connection_invalidated=True)
    assert api_proxy._blame_request(lost, engine, "t", {"id"}, True) is None


# ── SQL Server ──────────────────────────────────────────────────────────────

def test_a_sql_server_schedule_uses_sql_server_paging(monkeypatch):
    from app.core import engine as engine_module, security
    from app.services import scheduler_service
    seen = []
    monkeypatch.setattr(engine_module, "get_user_database_engine", lambda *a, **k: engine_returning([], seen))
    monkeypatch.setattr(security, "decrypt_string", lambda v: v)
    scheduler_service._fetch_rows({"encrypted_password": "x", "db_type": "sqlserver", "host": "h", "port": 1, "username": "u",
                                   "default_database": "d", "schema_name": "dbo", "table_name": "t", "allowed_columns": ["id"]})
    assert seen[0][0] == "SELECT [id] FROM [dbo].[t] ORDER BY (SELECT NULL) OFFSET :offset ROWS FETCH NEXT :limit ROWS ONLY"


def test_a_read_only_sql_server_login_is_called_read_only():
    granted = ["CONNECT", "SELECT", "VIEW ANY COLUMN ENCRYPTION KEY DEFINITION", "VIEW ANY COLUMN MASTER KEY DEFINITION"]
    driver = get_sql_driver("sqlserver")
    assert driver._summarise_privileges(granted)["can_write"] is False
    assert driver._summarise_privileges([*granted, "INSERT"])["can_write"] is True


# ── Listing tables ──────────────────────────────────────────────────────────

def test_one_table_that_cannot_be_counted_does_not_spoil_the_rest():
    conn = MagicMock()
    conn.execute.side_effect = [Exception("timed out"), MagicMock(scalar=lambda: 7)]
    count = get_sql_driver("postgresql").row_counter(conn)
    assert (count("s", "slow_view"), count("s", "t")) == (None, 7)
    conn.rollback.assert_called_once()   # Postgres refuses everything after an error until this


def test_counting_stops_when_it_has_taken_too_long():
    conn = MagicMock()
    assert get_sql_driver("mysql").row_counter(conn, seconds=-1)("s", "t") is None
    conn.execute.assert_not_called()


@pytest.mark.parametrize("path", sorted((ROOT / "app/drivers").glob("*.py")), ids=lambda p: p.name)
def test_drivers_connect_as_themselves(path):
    """A cloud driver that borrows its parent's connection loses its own TLS settings."""
    assert not re.search(r'get_user_database_engine\([^)]*db_type="', path.read_text())


def test_azure_requires_encryption_in_words_pymssql_knows(monkeypatch):
    """conn_properties is SQL that pymssql runs, not a place for connection options."""
    monkeypatch.setitem(sys.modules, "pyodbc", None)
    assert get_sql_driver("azure_sql").build_connection_url("h", 1433, "d", "u", "p").endswith("/d?encryption=require")


def test_sql_server_gets_no_login_if_it_will_not_encrypt():
    """A server, or someone in between, answers "encryption not supported"."""
    received = []
    server = socket.create_server(("127.0.0.1", 0))

    def answer():
        conn, _ = server.accept()
        with conn:
            conn.settimeout(3)
            received.append(conn.recv(4096)[0])
            options = bytes([0, 0, 11, 0, 6, 1, 0, 17, 0, 1, 255]) + bytes([16, 0, 0, 0, 0, 0]) + b"\x02"
            conn.sendall(bytes([4, 1, 0, 8 + len(options), 0, 0, 1, 0]) + options)
            try:
                received.extend(conn.recv(4096)[:1])
            except OSError:
                pass
    thread = threading.Thread(target=answer)
    thread.start()
    ok, said = get_sql_driver("sqlserver").test_connection("127.0.0.1", server.getsockname()[1], "d", "u", "p")
    thread.join(5)
    server.close()
    assert not ok and "encrypted connection" in said
    assert received == [0x12]      # the greeting, and no login (0x10)
