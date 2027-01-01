# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
An agent's totals cover every matching row, and only the columns it was given.

SQLite stands in for the user's database, dressed with the two things Postgres
has and it lacks: information_schema and to_char.
"""
import json
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import StaticPool

from app.drivers import get_sql_driver
from app.routes import mcp
from app.services import agent_tools

API = {"id": 5, "user_id": 7, "connection_id": 1, "base_path": "/api/o", "schema_name": "main",
       "table_name": "orders", "db_type": "postgresql",
       "allowed_columns": ["id", "country", "amount", "day"]}
AGENT = {"id": 9, "user_id": 7, "connection_ids": [1]}
ROWS = [(1, "IN", 10, "2026-01-05", 1), (2, "IN", 5, "2026-02-01", 2),
        (3, "US", 40, "2026-02-09", 3), (4, None, None, "2025-02-09", 4)]


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    event.listen(engine, "connect", lambda c, _: c.create_function(
        "to_char", 2, lambda value, shape: value and value[:len(shape)]))
    with engine.begin() as c:
        c.execute(text("ATTACH ':memory:' AS information_schema"))
        c.execute(text("CREATE TABLE information_schema.columns "
                       "(table_schema, table_name, column_name, data_type)"))
        for name, kind in (("id", "integer"), ("country", "text"), ("amount", "numeric"),
                           ("day", "date"), ("salary", "integer")):
            c.execute(text("INSERT INTO information_schema.columns VALUES ('main','orders',:n,:k)"),
                      {"n": name, "k": kind})
        c.execute(text("CREATE TABLE orders (id INT, country TEXT, amount INT, day TEXT, salary INT)"))
        for r in ROWS:
            c.execute(text("INSERT INTO orders VALUES (:a,:b,:c,:d,:e)"), dict(zip("abcde", r)))
    monkeypatch.setattr(agent_tools, "_get_engine", lambda api: engine)
    monkeypatch.setattr(agent_tools, "_log_request", lambda *a, **k: None)
    monkeypatch.setattr(agent_tools.APIService, "get_api_by_base_path", lambda p: API if p == "/api/o" else None)
    monkeypatch.setattr(mcp.AgentService, "record", lambda *a: None)
    return engine


def totals(*calculate, **args):
    r = mcp.call_tool(AGENT, "get_totals", {"path": "/api/o", "calculate": list(calculate), **args})
    said = r["content"][0]["text"]
    return said if r["isError"] else json.loads(said)


def test_every_calculation_over_the_whole_table(db):
    assert totals("count(*)", "count(amount)", "count_distinct(country)", "sum(amount)",
                  "avg(id)", "min(day)", "max(amount)") == {"more_groups": False, "data": [{
                      "count(*)": 4, "count(amount)": 3, "count_distinct(country)": 2, "sum(amount)": 55,
                      "avg(id)": 2.5, "min(day)": "2025-02-09", "max(amount)": 40}]}


def test_a_month_includes_its_year_and_filters_apply(db):
    assert totals("sum(amount)", group_by=["day__month"], filters={"day__gte": "2026-01-01"})["data"] == [
        {"day__month": "2026-01", "sum(amount)": 10}, {"day__month": "2026-02", "sum(amount)": 45}]


def test_the_largest_first_and_a_cut_list_says_so(db):
    args = {"group_by": ["country"], "order_by": "-sum(amount)", "filters": {"country__isnotnull": ""}}
    assert totals("sum(amount)", limit=1, **args) == {
        "data": [{"country": "US", "sum(amount)": 40}], "more_groups": True}
    assert totals("sum(amount)", limit=2, **args)["more_groups"] is False


@pytest.mark.parametrize("args", [
    {"calculate": ["max(salary)"]}, {"calculate": ["count(*)"], "group_by": ["salary"]},
    {"calculate": ["count(*)"], "filters": {"salary__gt": "1"}},
    {"calculate": ["count(*)"], "order_by": "salary"}])
def test_a_column_the_api_hides_stays_hidden(db, args):
    said = totals(*args.pop("calculate"), **args)
    assert isinstance(said, str) and "salary" in said


@pytest.mark.parametrize("calculation", [
    "sum(*)", "median(id)", "sum(id)+1", "sum(id); DROP TABLE orders", "sum(id) FROM orders--",
    'max(id") FROM x --)', "count(*), salary", "sum((SELECT salary))", ""])
def test_only_the_agreed_calculations_reach_the_database(db, calculation):
    assert "Cannot calculate" in totals(calculation)


def test_text_is_never_added_up_and_only_dates_have_months(db):
    assert totals("sum(country)") == "country is not a number: its type is text."
    assert totals("count(*)", group_by=["country__month"]) == "country is not a date: its type is text."


def test_a_refusal_from_the_database_never_carries_its_words(db, monkeypatch):
    monkeypatch.setattr(type(get_sql_driver("postgresql")), "aggregate", lambda *a: "secret_host(1)")
    assert "secret_host" not in totals("max(id)") and "could not calculate" in totals("max(id)")


def test_whole_numbers_keep_every_digit():
    assert agent_tools._whole(Decimal("9007199254740993.000")) == 9007199254740993
    assert agent_tools._whole(Decimal("2.5")) == 2.5 and agent_tools._whole(Decimal("NaN")) is None


@pytest.mark.parametrize("kind,number,date", [
    ("bigint", 1, 0), ("double precision", 1, 0), ("nullable(decimal(10, 2))", 1, 0), ("uint64", 1, 0),
    ("smallmoney", 1, 0), ("interval", 0, 0), ("bit", 0, 0), ("point", 0, 0), ("varchar", 0, 0),
    ("timestamp with time zone", 0, 1), ("nullable(datetime64(3))", 0, 1), ("datetimeoffset", 0, 1), ("time", 0, 0)])
def test_types_are_recognised(kind, number, date):
    assert bool(agent_tools._NUMBER.match(kind)) == bool(number)
    assert bool(agent_tools._DATE.match(kind)) == bool(date)


def test_sql_server_keeps_fractions_and_clickhouse_says_nothing_matched():
    mssql, click = get_sql_driver("sqlserver"), get_sql_driver("clickhouse")
    assert mssql.aggregate("avg", "[n]", "int") == "AVG(CAST([n] AS decimal(38, 6)))"
    assert mssql.aggregate("sum", "[n]", "money") == "SUM([n])"
    assert click.aggregate("sum", "`n`", "nullable(int64)") == "sumOrNull(toInt256(`n`))"
    assert click.aggregate("min", "`n`", "int32") == "minOrNull(`n`)"
