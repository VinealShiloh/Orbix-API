# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — OpenAPI 3.0 Spec Generator

Builds a complete OpenAPI 3.0 specification dict for a generated API endpoint.
No external libraries required — pure Python dict construction.

Data flows in from:
  - APIService.get_api_by_id()       → API config (methods, auth, columns, version)
  - table_metadata_cache.columns     → column names + DB types

The generated spec documents:
  - Collection endpoint: GET /api/{path}   (list + filter + sort + paginate + export)
  - Record endpoint:     GET /api/{path}/{id}  (single record fetch)
  - Security scheme     (ApiKeyAuth header if auth_type == "api_key")
"""

from typing import Optional


class OpenAPIService:
    """Generates OpenAPI 3.0 spec dicts for OrbixAPI-generated endpoints."""

    # Maps DB type strings (from information_schema) → (openapi_type, openapi_format)
    # Covers PostgreSQL, MySQL, and SQL Server type vocabularies.
    _DB_TYPE_MAP: dict[str, tuple[str, Optional[str]]] = {
        # ── PostgreSQL ──────────────────────────────────────
        "integer":                    ("integer",  None),
        "bigint":                     ("integer",  "int64"),
        "smallint":                   ("integer",  None),
        "serial":                     ("integer",  None),
        "bigserial":                  ("integer",  "int64"),
        "numeric":                    ("number",   None),
        "decimal":                    ("number",   None),
        "real":                       ("number",   "float"),
        "double precision":           ("number",   "double"),
        "boolean":                    ("boolean",  None),
        "character varying":          ("string",   None),
        "character":                  ("string",   None),
        "varchar":                    ("string",   None),
        "text":                       ("string",   None),
        "uuid":                       ("string",   "uuid"),
        "jsonb":                      ("object",   None),
        "json":                       ("object",   None),
        "date":                       ("string",   "date"),
        "timestamp":                  ("string",   "date-time"),
        "timestamp with time zone":   ("string",   "date-time"),
        "timestamp without time zone":("string",   "date-time"),
        "time":                       ("string",   "time"),
        "interval":                   ("string",   None),
        "bytea":                      ("string",   "byte"),
        "inet":                       ("string",   None),
        "cidr":                       ("string",   None),
        "macaddr":                    ("string",   None),
        "xml":                        ("string",   None),
        "array":                      ("array",    None),
        # ── MySQL ────────────────────────────────────────────
        "int":                        ("integer",  None),
        "tinyint":                    ("integer",  None),  # also matches SQL Server TINYINT
        "mediumint":                  ("integer",  None),
        "float":                      ("number",   "float"),
        "double":                     ("number",   "double"),
        "tinytext":                   ("string",   None),
        "mediumtext":                 ("string",   None),
        "longtext":                   ("string",   None),
        "datetime":                   ("string",   "date-time"),
        "year":                       ("integer",  None),
        # `bit`: SQL Server is always 1-bit boolean; MySQL BIT(1) is the
        # overwhelmingly common case and also boolean. BIT(N) for N>1 is rare
        # — users typically use BINARY/VARBINARY when they want byte-width.
        # Single mapping → boolean covers both dialects accurately.
        "bit":                        ("boolean",  None),
        "enum":                       ("string",   None),
        "set":                        ("string",   None),
        # ── SQL Server ───────────────────────────────────────
        "nvarchar":                   ("string",   None),
        "nchar":                      ("string",   None),
        "ntext":                      ("string",   None),
        "datetime2":                  ("string",   "date-time"),
        "datetimeoffset":             ("string",   "date-time"),
        "smalldatetime":              ("string",   "date-time"),
        "uniqueidentifier":           ("string",   "uuid"),
        "varbinary":                  ("string",   "byte"),
        "binary":                     ("string",   "byte"),
        "money":                      ("number",   None),
        "smallmoney":                 ("number",   None),
    }

    # All filter suffix operators OrbixAPI supports
    _FILTER_SUFFIXES = [
        ("__eq",        "string", "Exact match (default operator when no suffix given)"),
        ("__ne",        "string", "Not equal"),
        ("__gt",        "string", "Greater than"),
        ("__gte",       "string", "Greater than or equal"),
        ("__lt",        "string", "Less than"),
        ("__lte",       "string", "Less than or equal"),
        ("__like",      "string", "SQL LIKE pattern (use % as wildcard)"),
        ("__ilike",     "string", "Case-insensitive LIKE (PostgreSQL only; falls back to LIKE)"),
        ("__in",        "string", "Comma-separated list of values (e.g. 1,2,3)"),
        ("__notin",     "string", "Exclude comma-separated list of values"),
        ("__between",   "string", "Inclusive range, comma-separated (e.g. 2024-01-01,2024-12-31)"),
        ("__isnull",    "string", "Pass any value to filter rows where column IS NULL"),
        ("__isnotnull", "string", "Pass any value to filter rows where column IS NOT NULL"),
    ]

    @classmethod
    def _col_schema(cls, db_type: str, nullable: bool) -> dict:
        """Convert a DB type string to an OpenAPI schema fragment."""
        db_type_lower = db_type.lower().strip()
        oa_type, oa_fmt = cls._DB_TYPE_MAP.get(db_type_lower, ("string", None))
        schema: dict = {"type": oa_type}
        if oa_fmt:
            schema["format"] = oa_fmt
        if nullable:
            schema["nullable"] = True
        return schema

    @classmethod
    def _build_response_schema(cls, columns: list[dict], allowed_columns: Optional[list[str]]) -> dict:
        """Build the OpenAPI schema for a single row object."""
        visible = (
            {c["name"] for c in columns if c["name"] in allowed_columns}
            if allowed_columns
            else {c["name"] for c in columns}
        )
        properties = {}
        for col in columns:
            if col["name"] not in visible:
                continue
            properties[col["name"]] = cls._col_schema(
                col.get("type", "text"),
                col.get("nullable", True),
            )
        return {
            "type": "object",
            "properties": properties,
        }

    @classmethod
    def _common_query_params(cls, columns: list[dict], allowed_columns: Optional[list[str]]) -> list[dict]:
        """Returns the shared query parameters for the collection endpoint."""
        col_names = (
            [c["name"] for c in columns if c["name"] in allowed_columns]
            if allowed_columns
            else [c["name"] for c in columns]
        )

        params = [
            {
                "name": "page", "in": "query", "required": False,
                "description": "Page number for page-based pagination (default: 1).",
                "schema": {"type": "integer", "minimum": 1, "default": 1},
            },
            {
                "name": "per_page", "in": "query", "required": False,
                "description": "Rows per page (default: 50, max: 1000).",
                "schema": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 50},
            },
            {
                "name": "limit", "in": "query", "required": False,
                "description": "Limit rows returned (alternative to page/per_page).",
                "schema": {"type": "integer", "minimum": 1, "maximum": 1000},
            },
            {
                "name": "offset", "in": "query", "required": False,
                "description": "Skip N rows (use with limit for cursor-style pagination).",
                "schema": {"type": "integer", "minimum": 0},
            },
            {
                "name": "order_by", "in": "query", "required": False,
                "description": "Column to sort by. Prefix with `-` for descending (e.g. `-created_at`).",
                "schema": {
                    "type": "string",
                    **({"enum": col_names + [f"-{c}" for c in col_names]} if col_names else {}),
                },
            },
            {
                "name": "fields", "in": "query", "required": False,
                "description": "Comma-separated list of columns to return (e.g. `id,name,email`).",
                "schema": {"type": "string"},
            },
            {
                "name": "format", "in": "query", "required": False,
                "description": "Response format.",
                "schema": {"type": "string", "enum": ["json", "csv", "parquet"], "default": "json"},
            },
        ]

        # Add per-column filter params
        for col in columns:
            if col_names and col["name"] not in col_names:
                continue
            for suffix, _type, description in cls._FILTER_SUFFIXES:
                params.append({
                    "name": f"{col['name']}{suffix}",
                    "in": "query",
                    "required": False,
                    "description": f"Filter on `{col['name']}`: {description}",
                    "schema": {"type": _type},
                })

        return params

    @classmethod
    def generate_spec(cls, api: dict, columns: list[dict], base_url: str) -> dict:
        """
        Generate a complete OpenAPI 3.0 specification dict for a generated API.

        Args:
            api:      Result of APIService.get_api_by_id() — must include:
                      base_path, api_name, version, enabled_methods, auth_type,
                      allowed_columns, table_name, schema_name, connection_name
            columns:  List of {"name": str, "type": str, "nullable": bool} from
                      table_metadata_cache.columns (may be empty if cache miss)
            base_url: Server base URL (e.g. "http://localhost:8000")

        Returns:
            OpenAPI 3.0 dict ready for json.dumps()
        """
        base_path   = api["base_path"]          # e.g. /api/alice/orders/v1
        api_name    = api["api_name"]
        version     = api.get("version", 1)
        # GET, always. Writes are refused in the transport layer on every
        # endpoint, so a spec describing POST, PUT or DELETE would hand an
        # agent or a codegen tool an operation that can only ever return
        # 405. Rows declared before 2026-12-14 may still store a write verb;
        # it is ignored here rather than published. See DECISIONS.md.
        methods     = ["GET"]
        auth_type   = api.get("auth_type", "none")
        allowed     = api.get("allowed_columns")  # None = all columns

        row_schema     = cls._build_response_schema(columns, allowed)
        collection_params = cls._common_query_params(columns, allowed)

        # Security
        security_schemes = {}
        operation_security: list = []
        if auth_type == "api_key":
            security_schemes["ApiKeyAuth"] = {
                "type": "apiKey",
                "in": "header",
                "name": "X-API-Key",
                "description": "API key issued from the OrbixAPI dashboard.",
            }
            operation_security = [{"ApiKeyAuth": []}]

        # Build paths
        paths: dict = {}

        # ── Collection endpoint ──────────────────────────────────────────────
        collection_ops: dict = {}

        if "GET" in methods:
            collection_ops["get"] = {
                "summary": f"List {api_name} records",
                "description": (
                    f"Returns a paginated list of rows from `{api['schema_name']}.{api['table_name']}`. "
                    "Supports filtering, sorting, column selection, and multi-format export (JSON, CSV, Parquet)."
                ),
                "operationId": f"list_{api_name.lower().replace(' ', '_')}",
                "tags": [api_name],
                "parameters": collection_params,
                "responses": {
                    "200": {
                        "description": "Paginated result set",
                        "headers": {
                            "X-Total-Count": {
                                "description": "Total number of rows matching the filter (before pagination).",
                                "schema": {"type": "integer"},
                            }
                        },
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "data": {
                                            "type": "array",
                                            "items": row_schema,
                                        },
                                        "meta": {
                                            "type": "object",
                                            "properties": {
                                                "total":    {"type": "integer"},
                                                "page":     {"type": "integer"},
                                                "per_page": {"type": "integer"},
                                                "offset":   {"type": "integer"},
                                                "returned": {"type": "integer"},
                                                "has_more": {"type": "boolean"},
                                            }
                                        }
                                    }
                                }
                            },
                            "text/csv": {"schema": {"type": "string", "format": "binary"}},
                            "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
                        },
                    },
                    "400": {"description": "Invalid query parameters"},
                    "401": {"description": "Missing or invalid API key"},
                    "500": {"description": "Internal server error"},
                },
                **({"security": operation_security} if operation_security else {}),
            }

        if collection_ops:
            paths[base_path] = collection_ops

        # ── Single-record endpoint ───────────────────────────────────────────
        record_ops: dict = {}
        record_path = f"{base_path}/{{id}}"

        if "GET" in methods:
            record_ops["get"] = {
                "summary": f"Get a single {api_name} record",
                "operationId": f"get_{api_name.lower().replace(' ', '_')}_by_id",
                "tags": [api_name],
                "parameters": [
                    {
                        "name": "id",
                        "in": "path",
                        "required": True,
                        "description": "Primary key value of the record.",
                        "schema": {"type": "string"},
                    }
                ],
                "responses": {
                    "200": {
                        "description": "Single record",
                        "content": {"application/json": {"schema": row_schema}},
                    },
                    "404": {"description": "Record not found"},
                    "401": {"description": "Missing or invalid API key"},
                },
                **({"security": operation_security} if operation_security else {}),
            }

        if record_ops:
            paths[record_path] = record_ops

        # ── Assemble spec ────────────────────────────────────────────────────
        spec: dict = {
            "openapi": "3.0.3",
            "info": {
                "title": api_name,
                "version": f"v{version}",
                "description": (
                    f"Auto-generated REST API for `{api['schema_name']}.{api['table_name']}` "
                    f"on connection `{api.get('connection_name', '')}`. "
                    f"Generated by [Orbix](https://github.com/VinealShiloh/Orbix-API)."
                ),
            },
            "servers": [{"url": base_url, "description": "OrbixAPI server"}],
            "paths": paths,
            "components": {
                "schemas": {
                    api_name.replace(" ", ""): row_schema,
                },
                **({"securitySchemes": security_schemes} if security_schemes else {}),
            },
            "tags": [
                {
                    "name": api_name,
                    "description": (
                        f"Endpoints for `{api['schema_name']}.{api['table_name']}` "
                        f"(connection: {api.get('connection_name', '')})"
                    ),
                }
            ],
        }

        return spec
