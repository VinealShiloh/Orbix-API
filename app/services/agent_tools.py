# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
The seven things an agent can do. This file is the complete list.

Every tool that names a database goes through _connection(), and every tool
that names an API goes through _api(). Those two functions are the boundary:
they refuse anything outside the databases the person ticked, with the same
message as something that does not exist, so an agent cannot tell which.
"""
import json
import logging
import re
import time
from decimal import Decimal
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from starlette.requests import Request

from app.drivers import get_driver, get_sql_driver
from app.routes.api_proxy import (
    _RESERVED_PARAMS, _build_where, _get_engine, _is_safe_identifier, _log_request,
    _parse_filter_param, _serialize_value, explain_failure, serve_get,
)
from app.services.api_service import APIService
from app.services.connection_service import ConnectionService

MAX_ROWS = 200

log = logging.getLogger(__name__)


class ToolError(Exception):
    """A refusal the agent may read. Never put a driver error in one."""


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    pass


class SourceArgs(_Args):
    source_id: int = Field(description="From list_data_sources.")


class TableArgs(SourceArgs):
    schema_name: str = Field(description="From list_tables.")
    table_name: str = Field(description="From list_tables.")


class CreateArgs(TableArgs):
    columns: List[str] = Field(
        min_length=1,
        description="Columns to expose, from list_columns. Include only what is needed.")
    name: Optional[str] = Field(default=None, max_length=100, description="A readable name.")


class FetchArgs(_Args):
    path: str = Field(description="The API path, from list_apis or create_api.")
    filters: Dict[str, str] = Field(
        default_factory=dict,
        description="Column filters. Plain name means equals; suffixes are __gt, __gte, __lt, "
                    "__lte, __ne, __like, __in (comma separated), __between, __isnull. "
                    'Example: {"country": "India", "id__gt": "10"}')
    order_by: Optional[str] = Field(default=None, description="Column name; prefix - for descending.")
    limit: int = Field(default=50, ge=1, le=MAX_ROWS)
    offset: int = Field(default=0, ge=0)


class TotalsArgs(_Args):
    path: str = Field(description="The API path, from list_apis or create_api.")
    calculate: List[str] = Field(
        min_length=1, max_length=10,
        description='What to work out: "count(*)", "count_distinct(column)", "sum(column)", '
                    '"avg(column)", "min(column)", "max(column)".')
    group_by: List[str] = Field(
        default_factory=list, max_length=3,
        description="Columns to split the answer by. For a date, add __year, __month or __day. "
                    'Example: ["country", "ordered_at__month"]')
    filters: Dict[str, str] = Field(default_factory=dict, description="As in fetch_rows.")
    order_by: Optional[str] = Field(
        default=None, description='One of the calculations or groups; prefix - for largest first. '
                                  'Example: "-sum(amount)"')
    limit: int = Field(default=100, ge=1, le=MAX_ROWS, description="The most groups to return.")


# ── The boundary ─────────────────────────────────────────────────────────────

def _connection(agent: dict, source_id: int) -> dict:
    conn = None
    if source_id in agent["connection_ids"]:
        conn = ConnectionService.get_connection_by_id(source_id, agent["user_id"])
    if not conn or not conn["is_active"]:
        raise ToolError("No such data source. Call list_data_sources.")
    return conn


def _api(agent: dict, path: str) -> dict:
    api = APIService.get_api_by_base_path(path)
    if (not api or api["user_id"] != agent["user_id"]
            or api["connection_id"] not in agent["connection_ids"]):
        raise ToolError("No such API. Call list_apis.")
    return api


def _login(conn: dict) -> tuple:
    return (conn["host"], conn["port"], conn["default_database"],
            conn["username"], conn["password"])


def _columns(conn: dict, schema: str, table: str) -> List[dict]:
    meta = get_driver(conn["db_type"]).get_columns(*_login(conn), schema, table)
    columns = (meta or {}).get("columns")
    if not columns:
        raise ToolError("No such table. Call list_tables.")
    return columns


# ── Tools ────────────────────────────────────────────────────────────────────

def list_data_sources(agent: dict, args: NoArgs) -> Any:
    return [
        {"source_id": c["id"], "name": c["connection_name"], "type": c["db_type_name"]}
        for c in ConnectionService.get_user_connections(agent["user_id"])
        if c["id"] in agent["connection_ids"] and c["is_active"]
    ]


def list_tables(agent: dict, args: SourceArgs) -> Any:
    conn = _connection(agent, args.source_id)
    driver = get_driver(conn["db_type"])
    return [
        {"schema_name": schema, "table_name": t["table_name"], "rows": t.get("row_count")}
        for schema in driver.get_schemas(*_login(conn))
        for t in driver.get_tables(*_login(conn), schema)
    ]


def list_columns(agent: dict, args: TableArgs) -> Any:
    conn = _connection(agent, args.source_id)
    return [{"name": c["name"], "type": c["type"]}
            for c in _columns(conn, args.schema_name, args.table_name)]


def list_apis(agent: dict, args: NoArgs) -> Any:
    return [
        {"name": a["api_name"], "path": a["base_path"], "source_id": a["connection_id"],
         "table": f'{a["schema_name"]}.{a["table_name"]}',
         "columns": a["allowed_columns"] or "all"}
        for a in APIService.get_user_apis(agent["user_id"])
        if a["connection_id"] in agent["connection_ids"] and a["is_active"]
    ]


def create_api(agent: dict, args: CreateArgs) -> Any:
    conn = _connection(agent, args.source_id)
    real = {c["name"] for c in _columns(conn, args.schema_name, args.table_name)}
    columns = list(dict.fromkeys(args.columns))
    unknown = [c for c in columns if c not in real]
    if unknown:
        raise ToolError(f"No such column: {', '.join(unknown)}. Call list_columns.")
    unsafe = [c for c in columns if not _is_safe_identifier(c)]
    if unsafe:
        raise ToolError(f"Orbix cannot expose these column names: {', '.join(unsafe)}.")

    # A new version never deprecates the older ones here, unlike the form on
    # the website: an agent adds APIs, it does not change the ones you made.
    version = APIService.get_next_version(
        agent["user_id"], conn["id"], args.schema_name, args.table_name)
    slug = re.sub(r"[^a-z0-9]+", "-", args.table_name.lower()).strip("-") or "table"
    path = APIService.generate_base_path(slug, agent["username"], version)
    while APIService.check_api_exists(agent["user_id"], path):
        version += 1
        path = APIService.generate_base_path(slug, agent["username"], version)

    api = APIService.create_api(
        user_id=agent["user_id"], connection_id=conn["id"],
        api_name=(args.name or "").strip() or APIService.generate_api_name(args.table_name),
        schema_name=args.schema_name, table_name=args.table_name,
        base_path=path, enabled_methods=["GET"],
        auth_type="api_key",          # never "none": an agent cannot publish openly
        allowed_columns=columns, version=version, created_by_agent=agent["name"],
    )
    return {"name": api["api_name"], "path": api["base_path"], "columns": columns,
            "next": "Call fetch_rows with this path. Other programs need an API key, "
                    "which only the owner can create in Orbix."}


def _agent_request(api: dict, query: dict) -> Request:
    return Request({
        "type": "http", "method": "GET", "path": api["base_path"],
        "query_string": urlencode(query).encode(), "headers": [(b"user-agent", b"orbix-agent")],
        "client": None, "server": None, "scheme": "http",
    })


def fetch_rows(agent: dict, args: FetchArgs) -> Any:
    api = _api(agent, args.path)
    reserved = [k for k in args.filters if k in _RESERVED_PARAMS]
    if reserved:
        raise ToolError(f"Not a column filter: {', '.join(reserved)}.")
    query = {**args.filters, "limit": args.limit, "offset": args.offset, "format": "json"}
    if args.order_by:
        query["order_by"] = args.order_by

    # Same code path as a REST call, so filters, column limits, snapshots and
    # request logging cannot drift between the two.
    response = serve_get(_agent_request(api, query), api, None, None, time.time())
    body = json.loads(response.body)
    if response.status_code != 200:
        raise ToolError(body.get("error", "The request failed."))
    return body


_CALCULATION = re.compile(r"(count|count_distinct|sum|avg|min|max)\((\*|[A-Za-z_][A-Za-z0-9_]*)\)")
_DATE_PARTS = {"__year": 4, "__month": 7, "__day": 10}
# Databases disagree about adding up text: MySQL answers 0. So types are checked here.
_NUMBER = re.compile(r"(nullable\(|lowcardinality\()*"
                     r"(u?int\d*|integer|(tiny|small|medium|big)int|numeric|decimal|real|double|float|(small)?money)"
                     r"(?![a-z])")
_DATE = re.compile(r"(nullable\(|lowcardinality\()*(date|timestamp|smalldatetime)")


def _whole(value):
    """A sum of whole numbers can arrive as a decimal. Keep every digit of it."""
    if isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value():
        return int(value)
    return _serialize_value(value)


def get_totals(agent: dict, args: TotalsArgs) -> Any:
    api, started = _api(agent, args.path), time.time()
    driver = get_sql_driver(api["db_type"])
    table = driver.qualified_table(api["schema_name"], api["table_name"])
    engine = _get_engine(api)
    with engine.connect() as conn:      # empty for a Postgres materialized view
        kinds = {name: str(kind).lower() for name, kind in conn.execute(text(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = :schema AND table_name = :table"),
            {"schema": api["schema_name"], "table": api["table_name"]})}

    used = set()

    def column(name: str) -> str:
        allowed = api["allowed_columns"] or kinds
        if not _is_safe_identifier(name) or (allowed and name not in allowed):
            raise ToolError(f"This API has no column {name}. Call list_apis.")
        used.add(name)
        return driver.quote(name)

    def need(kind: re.Pattern, name: str, what: str) -> None:
        if name in kinds and not kind.match(kinds[name]):
            raise ToolError(f"{name} is not a {what}: its type is {kinds[name]}.")

    groups: Dict[str, str] = {}
    for raw in args.group_by:
        part = next((p for p in _DATE_PARTS if raw.endswith(p)), None) if raw not in kinds else None
        name = raw[:-len(part)] if part else raw
        groups[raw] = column(name)
        if part:
            need(_DATE, name, "date")
            groups[raw] = driver.date_prefix(groups[raw], _DATE_PARTS[part])

    answers = dict(groups)
    for raw in args.calculate:
        found = _CALCULATION.fullmatch(raw)
        function, name = found.groups() if found else (None, None)
        if not found or (name == "*" and function != "count"):
            raise ToolError(f"Cannot calculate {raw}. Use count(*), count_distinct(column), "
                            "sum(column), avg(column), min(column) or max(column).")
        if function in ("sum", "avg"):
            need(_NUMBER, name, "number")
        if name == "*":
            answers[raw] = "COUNT(*)"
        elif function.startswith("count"):
            answers[raw] = f"COUNT({'DISTINCT ' if function == 'count_distinct' else ''}{column(name)})"
        else:
            answers[raw] = driver.aggregate(function, column(name), kinds.get(name, ""))

    wanted = (args.order_by or "").removeprefix("-")
    if wanted and wanted not in answers:
        raise ToolError(f"Cannot sort by {wanted}. Use one of: {', '.join(answers)}.")

    where, bind, error = _build_where(
        driver.quote, args.filters, api["db_type"], allowed_columns=api["allowed_columns"],
        check_value=driver.value_checker(engine, api["schema_name"], api["table_name"]) if args.filters else None)
    if error:
        raise ToolError(error)
    used |= {_parse_filter_param(k)[0] for k in args.filters}

    sql = f"SELECT {', '.join(answers.values())} FROM {table}{where}"
    if groups:
        order = [f"{answers[wanted]} {'DESC' if args.order_by.startswith('-') else 'ASC'}"] if wanted else []
        order += [g for name, g in groups.items() if name != wanted]
        sql += (f" GROUP BY {', '.join(groups.values())} ORDER BY {', '.join(order)} "
                + driver.build_pagination(args.limit + 1, 0))
        bind = {**bind, "limit": args.limit + 1, "offset": 0}     # one extra shows there are more

    request = _agent_request(api, {**args.filters, "calculate": ",".join(args.calculate)})
    query_started = None
    try:
        with engine.connect() as conn:
            query_started = time.monotonic()
            rows = conn.execute(text(sql), bind).fetchall()
    except Exception as e:
        status, reason = explain_failure(e, query_started, engine, table, used, bool(args.filters)) or (500, None)
        _log_request(request, api, "GET", status, started, error_message=reason or type(e).__name__)
        if not reason and not (query_started and isinstance(e, DBAPIError)):
            raise
        log.warning("get_totals refused by the database: %s", type(e).__name__)
        raise ToolError(reason or "The database could not calculate that. Check the column types "
                                  "with list_columns.")
    _log_request(request, api, "GET", 200, started)
    return {"data": [dict(zip(answers, map(_whole, r))) for r in rows[:args.limit]],
            "more_groups": len(rows) > args.limit}


TOOLS = {
    "list_data_sources": (list_data_sources, NoArgs,
                          "List the databases you may use."),
    "list_tables": (list_tables, SourceArgs,
                    "List the tables and views in a database."),
    "list_columns": (list_columns, TableArgs,
                     "List a table's columns and their types."),
    "list_apis": (list_apis, NoArgs,
                  "List existing read-only APIs. Check here before creating one."),
    "create_api": (create_api, CreateArgs,
                   "Publish a read-only API over one table. It always requires an API key."),
    "fetch_rows": (fetch_rows, FetchArgs,
                   f"Read rows through an API, at most {MAX_ROWS} per call."),
    "get_totals": (get_totals, TotalsArgs,
                   "Count, add up, average, or find the lowest and highest, over every matching "
                   "row. Use this, never fetch_rows, for a total."),
}

# What the activity log says a call was about. Filter values are left out: they
# can hold personal data, and the log only needs to say what was touched.
def target_of(args: Dict[str, Any]) -> Optional[str]:
    if args.get("path"):
        return str(args["path"])
    if args.get("table_name"):
        return f'source {args.get("source_id")}: {args.get("schema_name")}.{args["table_name"]}'
    if args.get("source_id") is not None:
        return f'source {args["source_id"]}'
    return None
