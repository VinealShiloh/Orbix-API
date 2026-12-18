# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — GraphQL Schema Builder
Dynamically builds a per-user GraphQL schema from their published REST APIs.

Protocol:  POST /graphql/{username}
Transport: HTTP JSON (no WebSocket / SSE required)
Library:   graphql-core >= 3.2  (pure Python, no heavy framework needed)

Schema design:
  - One GraphQLObjectType per active API (table_name → type name)
  - Fields come from live DB column introspection (cached 60 s per user)
  - Each resolver accepts: limit, offset, orderBy, filter (JSON string)
  - The `filter` argument reuses OrbixAPI's existing filter syntax:
      {"status__eq": "active", "age__gte": "25"}
    which maps directly to the REST API's query-parameter filter format.
  - Auth is validated at the route level before schema execution.

Cache:
  - Schemas are cached per username for _SCHEMA_TTL seconds.
  - On cache miss the schema is rebuilt from DB introspection.
  - Use APIService.invalidate_api_cache() to force rebuild.
"""

import json
import threading
import time
from typing import Any

from graphql import (
    GraphQLArgument,
    GraphQLField,
    GraphQLFloat,
    GraphQLInt,
    GraphQLBoolean,
    GraphQLList,
    GraphQLNonNull,
    GraphQLObjectType,
    GraphQLSchema,
    GraphQLString,
    graphql_sync,
)
from sqlalchemy import text

from app.services.api_service import APIService
from app.drivers import get_sql_driver

# ---------------------------------------------------------------------------
# Scalar mapping
# ---------------------------------------------------------------------------

_OA_TYPE_TO_GQL = {
    "integer": GraphQLInt,
    "number":  GraphQLFloat,
    "boolean": GraphQLBoolean,
    "string":  GraphQLString,
    "object":  GraphQLString,   # JSONB / JSON → serialized as string
    "array":   GraphQLString,   # arrays → serialized as string
}

# DB type → (openapi_type, _) from OpenAPIService._DB_TYPE_MAP
_DB_TYPE_MAP = {
    "integer": "integer", "bigint": "integer", "smallint": "integer",
    "serial": "integer", "bigserial": "integer",
    "numeric": "number", "decimal": "number", "real": "number",
    "double precision": "number", "float": "number", "double": "number",
    "boolean": "boolean", "bool": "boolean",
    "character varying": "string", "character": "string", "varchar": "string",
    "text": "string", "uuid": "string", "date": "string",
    "timestamp": "string", "timestamp with time zone": "string",
    "timestamp without time zone": "string", "datetime": "string",
    "datetime2": "string", "time": "string", "interval": "string",
    "bytea": "string", "inet": "string", "cidr": "string",
    "macaddr": "string", "xml": "string",
    "jsonb": "object", "json": "object",
    "array": "array",
    "int": "integer", "tinyint": "integer", "mediumint": "integer",
    "tinytext": "string", "mediumtext": "string", "longtext": "string",
    "year": "integer", "bit": "string", "enum": "string", "set": "string",
    "nvarchar": "string", "nchar": "string", "ntext": "string",
    "uniqueidentifier": "string", "varbinary": "string", "binary": "string",
    "money": "number", "smallmoney": "number",
}


def _db_type_to_gql_scalar(db_type: str):
    """Map a DB type string to a GraphQL scalar type."""
    oa_type = _DB_TYPE_MAP.get(db_type.lower().strip(), "string")
    return _OA_TYPE_TO_GQL.get(oa_type, GraphQLString)


# ---------------------------------------------------------------------------
# Schema cache
# ---------------------------------------------------------------------------

_SCHEMA_TTL = 60  # seconds

_schema_cache: dict[str, tuple[GraphQLSchema, float]] = {}
_schema_lock = threading.Lock()


def _cache_get(username: str):
    now = time.monotonic()
    with _schema_lock:
        entry = _schema_cache.get(username)
        if entry and now < entry[1]:
            return entry[0]
    return None


def _cache_set(username: str, schema: GraphQLSchema):
    with _schema_lock:
        _schema_cache[username] = (schema, time.monotonic() + _SCHEMA_TTL)


def invalidate_schema_cache(username: str):
    """Force schema rebuild on next request for this user."""
    with _schema_lock:
        _schema_cache.pop(username, None)


# ---------------------------------------------------------------------------
# Column introspection
# ---------------------------------------------------------------------------

def _get_columns(api: dict) -> list[dict]:
    """
    Return column metadata for the API's table.
    Uses the driver's SQL introspection — same path as openapi_service.py.
    Returns [] on error (schema builder skips tables with no columns).
    """
    try:
        driver = get_sql_driver(api.get("db_type", "postgresql"))
        result = driver.get_columns(
            api["host"], api["port"], api["default_database"],
            api["username"], api["password"],
            api["schema_name"], api["table_name"],
        )
        if isinstance(result, dict) and "columns" in result:
            return result["columns"]
        if isinstance(result, list):
            return result
    except Exception:
        pass
    return []


# ---------------------------------------------------------------------------
# Resolver factory
# ---------------------------------------------------------------------------

def _make_resolver(api: dict):
    """
    Return a GraphQL resolver function for *api*.
    The resolver accepts limit / offset / orderBy / filter arguments and
    executes a SQL query using the same engine + driver as the REST proxy.
    """
    from app.routes.api_proxy import _build_where, _get_engine, _row_to_dict, _serialize_value

    def resolver(root, info, limit: int = 100, offset: int = 0,
                 orderBy: str = None, filter: str = None) -> list[dict]:

        from graphql import GraphQLError

        # Parse filter JSON → dict of query params (same format as REST)
        filter_params: dict[str, str] = {}
        if filter:
            try:
                parsed = json.loads(filter)
                if not isinstance(parsed, dict):
                    raise GraphQLError("'filter' must be a JSON object, e.g. {\"status\": \"active\"}")
                filter_params = {k: str(v) for k, v in parsed.items()}
            except (json.JSONDecodeError, TypeError):
                raise GraphQLError("'filter' contains invalid JSON")

        engine  = _get_engine(api)
        driver  = get_sql_driver(api.get("db_type", "postgresql"))
        db_type = api.get("db_type", "postgresql")
        q       = driver.quote
        allowed = api.get("allowed_columns")
        fq_table = driver.qualified_table(api["schema_name"], api["table_name"])

        # Build WHERE — surface errors instead of silently returning all rows
        where_sql, bind, err = _build_where(q, filter_params, db_type, allowed)
        if err:
            raise GraphQLError(f"Invalid filter: {err}")

        # ORDER BY — surface errors instead of silently ignoring the sort
        order_sql = ""
        if orderBy:
            import re
            desc = orderBy.startswith("-")
            col  = orderBy.lstrip("-")
            if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', col):
                raise GraphQLError(f"Invalid orderBy column name: '{col}'")
            if allowed is not None and col not in allowed:
                raise GraphQLError(f"Sort column '{col}' is not allowed for this API")
            direction = "DESC" if desc else "ASC"
            order_sql = f" ORDER BY {q(col)} {direction}"

        # Pagination
        limit  = max(1, min(limit or 100, 1000))
        offset = max(0, offset or 0)

        select_cols = driver.select_clause(allowed)
        sql = (
            f"SELECT {select_cols} FROM {fq_table}{where_sql}{order_sql}"
            + " " + driver.build_pagination(limit, offset)
        )

        bind["limit"] = limit
        bind["offset"] = offset

        with engine.connect() as conn:
            result  = conn.execute(text(sql), bind)
            columns = list(result.keys())
            rows    = [_row_to_dict(row, columns) for row in result.fetchall()]

        # Serialize non-JSON-safe values (dates, Decimals, bytes)
        return [
            {k: _serialize_value(v) for k, v in row.items()}
            for row in rows
        ]

    return resolver


# ---------------------------------------------------------------------------
# Schema builder
# ---------------------------------------------------------------------------

def _build_schema(apis: list[dict]) -> GraphQLSchema:
    """Build a fresh GraphQLSchema from the given API configs."""
    query_fields: dict[str, GraphQLField] = {}
    seen_type_names: set[str] = set()

    for api in apis:
        table_name = api.get("table_name", "")
        if not table_name:
            continue

        # Sanitize type name (GraphQL types must be [A-Za-z_][A-Za-z0-9_]*)
        type_name = "".join(c if c.isalnum() else "_" for c in table_name).lstrip("0123456789") or f"T_{table_name}"
        type_name = type_name[0].upper() + type_name[1:]

        # Handle duplicate table names (shouldn't happen but be safe)
        if type_name in seen_type_names:
            type_name = f"{type_name}_{api.get('id', 0)}"
        seen_type_names.add(type_name)

        # Introspect columns
        columns = _get_columns(api)
        if not columns:
            # Fall back to a generic id + data shape if introspection fails
            columns = [{"name": "id", "type": "integer", "nullable": True}]

        allowed = api.get("allowed_columns") or []
        type_fields: dict[str, GraphQLField] = {}

        for col in columns:
            col_name = col.get("name", "")
            if not col_name:
                continue
            if allowed and col_name not in allowed:
                continue
            scalar = _db_type_to_gql_scalar(col.get("type", "text"))
            type_fields[col_name] = GraphQLField(scalar)

        if not type_fields:
            continue

        row_type = GraphQLObjectType(type_name, type_fields)

        resolver = _make_resolver(api)
        query_fields[table_name] = GraphQLField(
            GraphQLList(GraphQLNonNull(row_type)),
            description=(
                f"Query the `{api['schema_name']}.{table_name}` table. "
                f"Use `filter` as a JSON string: {{\"col__gte\": \"value\"}}."
            ),
            args={
                "limit":   GraphQLArgument(GraphQLInt, description="Max rows (default 100, max 1000)"),
                "offset":  GraphQLArgument(GraphQLInt, description="Rows to skip (default 0)"),
                "orderBy": GraphQLArgument(GraphQLString, description="Column name; prefix with - for DESC (e.g. -created_at)"),
                "filter":  GraphQLArgument(
                    GraphQLString,
                    description=(
                        'JSON filter string using OrbixAPI operators. '
                        'Example: {"age__gte": "25", "status__eq": "active"}'
                    ),
                ),
            },
            resolve=resolver,
        )

    if not query_fields:
        # Return a minimal valid schema when the user has no APIs
        query_fields["_ping"] = GraphQLField(
            GraphQLString,
            description="Returns 'pong'. Available when no APIs are published.",
            resolve=lambda root, info: "pong",
        )

    query_type = GraphQLObjectType("Query", query_fields)
    return GraphQLSchema(query=query_type)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get_schema(username: str) -> GraphQLSchema:
    """
    Return the cached schema for *username*, rebuilding if stale.
    Thread-safe.
    """
    schema = _cache_get(username)
    if schema is not None:
        return schema

    apis   = APIService.get_active_apis_by_username(username)
    schema = _build_schema(apis)
    _cache_set(username, schema)
    return schema


def execute_query(username: str, query: str, variables: dict | None = None,
                  operation_name: str | None = None) -> dict[str, Any]:
    """
    Execute a GraphQL *query* string against the schema for *username*.
    Returns a dict ready to be serialised as the HTTP response body.
    """
    schema = get_schema(username)
    result = graphql_sync(
        schema,
        query,
        variable_values=variables or {},
        operation_name=operation_name,
    )

    response: dict[str, Any] = {}
    if result.data is not None:
        response["data"] = result.data
    if result.errors:
        response["errors"] = [
            {"message": str(e), "locations": [{"line": l.line, "column": l.column} for l in (e.locations or [])]}
            for e in result.errors
        ]

    return response
