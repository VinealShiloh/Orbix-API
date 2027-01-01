# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - API Proxy Routes
Handles requests to generated APIs - routes CRUD operations to user databases
"""

import io
import re
import csv
import json
import math
import time
import base64
import logging
import ipaddress
import anyio
import pyarrow as pa
import pyarrow.parquet as pq

log = logging.getLogger(__name__)

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from datetime import datetime, date, time as clock_time
from decimal import Decimal
from app.services.api_service import APIService
from app.core.config import settings
from app.core.engine import get_platform_engine, get_user_database_engine
from app.drivers import get_sql_driver
from app.middleware.rate_limit_headers import apply_rate_limit_headers
from app.core.rate_limiter import check_api_key_rate_limit

router = APIRouter()

# Safe column/identifier name pattern — allows letters, digits, underscores only
_SAFE_IDENTIFIER_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


def _is_safe_identifier(name: str) -> bool:
    """Return True if `name` is a safe SQL identifier (no injection risk)."""
    return bool(_SAFE_IDENTIFIER_RE.match(name))


def _sanitize_filename(name: str) -> str:
    """Strip characters that are unsafe in Content-Disposition filenames."""
    return re.sub(r'[^\w\-]', '_', name)


_SENSITIVE_PARAM_KEYS = frozenset({"password", "token", "key", "secret", "api_key", "apikey", "auth"})


def _sanitize_params(params: dict) -> dict:
    """Replace values of sensitive query param keys with [REDACTED] before logging."""
    return {
        k: "[REDACTED]" if k.lower() in _SENSITIVE_PARAM_KEYS else v
        for k, v in params.items()
    }


def _loggable_params(request: Request):
    """Query parameters as JSON for api_logs, or None. Postgres refuses NUL in JSONB."""
    params = _sanitize_params(dict(request.query_params))
    if not params:
        return None
    return json.dumps({k.replace("\0", ""): v.replace("\0", "") for k, v in params.items()})


def _loggable_ip(request: Request):
    """
    The client address, or None if it is not one. It can come from
    X-Forwarded-For, so a caller can put anything there, and api_logs.ip_address
    is INET.
    """
    try:
        return str(ipaddress.ip_address(request.client.host))
    except (AttributeError, ValueError):
        return None


def _serialize_value(val):
    """Turn whatever a driver returns into something JSON can hold."""
    if val is None or isinstance(val, (str, int)):
        return val
    if isinstance(val, Decimal):
        val = float(val)
    if isinstance(val, float):
        return val if math.isfinite(val) else None   # JSON has no NaN or infinity
    if isinstance(val, (datetime, date, clock_time)):
        return val.isoformat()
    if isinstance(val, (bytes, bytearray, memoryview)):
        return bytes(val).hex()
    if isinstance(val, (list, tuple)):
        return [_serialize_value(v) for v in val]
    if isinstance(val, dict):
        return {k: _serialize_value(v) for k, v in val.items()}
    return str(val)


# ---------------------------------------------------------------------------
# Filter operator registry
# ---------------------------------------------------------------------------

# Simple operators: key → SQL operator (col OP :param)
# Sorted by key length DESC so longer suffixes match before shorter ones
_SIMPLE_OPERATORS = {
    "__ilike": "ILIKE",   # sent as LIKE where the database has no ILIKE
    "__like":  "LIKE",
    "__gte":   ">=",
    "__lte":   "<=",
    "__gt":    ">",
    "__lt":    "<",
    "__ne":    "!=",
}

_HAS_ILIKE = {"postgresql", "postgres", "supabase", "neon", "rds_postgres", "cloudsql_postgres", "clickhouse"}

# Special operators requiring custom SQL generation — sorted by length DESC
_SPECIAL_OPERATORS = sorted(
    ["__isnotnull", "__isnull", "__between", "__notin", "__in"],
    key=len,
    reverse=True,
)

# Query params that are never treated as column filters
_RESERVED_PARAMS = {"limit", "offset", "order_by", "sort", "fields", "columns", "format", "page", "per_page"}


def _parse_filter_param(key: str):
    """
    Parse a query parameter key into (column_name, operator_tag).

    operator_tag is a SQL operator string for simple ops, or the
    special suffix string (e.g. "__in") for complex ops.

    Longer suffixes are checked first to prevent ambiguous matches.
    """
    # Special operators first (longest first — prevents prefix ambiguity)
    for suffix in _SPECIAL_OPERATORS:
        if key.endswith(suffix) and key != suffix:
            return key[: -len(suffix)], suffix

    # Simple operators (already ordered by length in dict)
    for suffix, op in sorted(_SIMPLE_OPERATORS.items(), key=lambda x: len(x[0]), reverse=True):
        if key.endswith(suffix) and key != suffix:
            return key[: -len(suffix)], op

    return key, "="


def _build_filter_fragment(q_func, col: str, op: str, raw_val: str, prefix: str, db_type: str = "postgresql"):
    """
    Build a single WHERE fragment and its bind parameters.

    Returns:
        (sql_fragment: str | None, bind_params: dict, error: str | None)

    Returns (None, {}, error_msg) when the filter is invalid (caller should 400).
    """
    # ── Identifier safety check ──────────────────────────────────────────────
    if not _is_safe_identifier(col):
        return None, {}, f"Invalid column name: '{col}'"

    qcol = q_func(col)

    # ── IS NULL / IS NOT NULL ────────────────────────────────────────────────
    if op == "__isnull":
        is_null = raw_val.lower() in ("true", "1", "yes", "")
        return (f"{qcol} IS NULL" if is_null else f"{qcol} IS NOT NULL"), {}, None

    if op == "__isnotnull":
        return f"{qcol} IS NOT NULL", {}, None

    # ── IN ───────────────────────────────────────────────────────────────────
    if op == "__in":
        values = [v.strip() for v in raw_val.split(",") if v.strip()]
        if not values:
            return "1=0", {}, None   # empty IN → no results
        placeholders = ", ".join(f":{prefix}_{i}" for i in range(len(values)))
        params = {f"{prefix}_{i}": v for i, v in enumerate(values)}
        return f"{qcol} IN ({placeholders})", params, None

    # ── NOT IN ───────────────────────────────────────────────────────────────
    if op == "__notin":
        values = [v.strip() for v in raw_val.split(",") if v.strip()]
        if not values:
            return "1=1", {}, None   # empty NOT IN → all results
        placeholders = ", ".join(f":{prefix}_{i}" for i in range(len(values)))
        params = {f"{prefix}_{i}": v for i, v in enumerate(values)}
        return f"{qcol} NOT IN ({placeholders})", params, None

    # ── BETWEEN ──────────────────────────────────────────────────────────────
    if op == "__between":
        parts = [v.strip() for v in raw_val.split(",", 1)]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            return None, {}, f"'{col}__between' requires two comma-separated values, got: '{raw_val}'"
        params = {f"{prefix}_a": parts[0], f"{prefix}_b": parts[1]}
        return f"{qcol} BETWEEN :{prefix}_a AND :{prefix}_b", params, None

    if op == "ILIKE" and db_type not in _HAS_ILIKE:
        op = "LIKE"   # MySQL/SQL Server LIKE is case-insensitive by default

    # ── Standard simple operator ─────────────────────────────────────────────
    return f"{qcol} {op} :{prefix}", {prefix: raw_val}, None


def _build_select_with_aliases(driver, allowed_columns, aliases):
    """
    Build the SELECT column list, emitting `col AS alias` where an alias is
    defined. aliases is a {original_name: alias_name} dict (may be None / {}).

    When allowed_columns is None/empty: returns "*" — aliases can't apply to a
    wildcard because we don't know the column list here. The UI enforces that
    users opt into column selection if they want renames, so this is fine.

    Caller is responsible for ensuring allowed_columns contains safe identifiers;
    aliases are quoted with the driver's identifier quoter.
    """
    if not allowed_columns:
        return "*"
    aliases = aliases or {}
    parts = []
    for col in allowed_columns:
        alias = aliases.get(col)
        if alias and alias != col:
            parts.append(f"{driver.quote(col)} AS {driver.quote(alias)}")
        else:
            parts.append(driver.quote(col))
    return ", ".join(parts)


def _build_where(q_func, params: dict, db_type: str = "postgresql", allowed_columns=None, check_value=None):
    """
    Build WHERE clause and bind params from the remaining (non-reserved) query params.

    Returns:
        (where_sql: str, bind_params: dict, error: str | None)

    error is set if any filter is invalid; caller should return a 400.
    check_value(column, value) returns the value to send, or raises ValueError.
    """
    clauses = []
    bind = {}

    for i, (raw_key, val) in enumerate(params.items()):
        col, op = _parse_filter_param(raw_key)

        # Validate filter column against allowed_columns if defined
        if allowed_columns and col not in allowed_columns:
            return "", {}, f"Filter on column '{col}' is not allowed"

        if check_value and op not in ("__isnull", "__isnotnull", "LIKE", "ILIKE"):
            many = op in ("__in", "__notin", "__between")
            parts = [v.strip() for v in val.split(",")] if many else [val]
            try:
                val = ",".join(check_value(col, v) if v or not many else v for v in parts)
            except ValueError:
                return "", {}, BAD_VALUE

        fragment, frag_params, err = _build_filter_fragment(q_func, col, op, val, f"f{i}", db_type)
        if err:
            return "", {}, err

        clauses.append(fragment)
        bind.update(frag_params)

    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return where_sql, bind, None


def _row_to_dict(row, columns, decoders=None):
    """Convert a database row to a dictionary."""
    decoders = decoders or {}
    return {
        col: _serialize_value(decoders[i](row[i]) if i in decoders else row[i])
        for i, col in enumerate(columns)
    }


def _as_json(value):
    """Nested values as JSON text, for formats with nowhere to nest them."""
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value


def _parquet_column(values: list):
    try:
        return pa.array(values)
    except (pa.ArrowInvalid, pa.ArrowTypeError):
        # Mixed types, such as a ClickHouse tuple. Parquet columns have one type.
        return pa.array([None if v is None else str(_as_json(v)) for v in values])


def _rows_to_parquet(rows: list[dict], columns: list[str]) -> bytes:
    """
    Serialize rows to Parquet format using pyarrow with Snappy compression.
    Snappy is the standard for analytics pipelines (pandas, Spark, DuckDB all support it).

    Uses a chunked ParquetWriter (10 000 rows per row group) so peak RAM stays
    bounded regardless of result-set size.  Full bytes are still returned in one
    shot — the chunking halves peak memory vs building one giant pa.Table.
    """
    CHUNK = 10_000
    buf = io.BytesIO()
    writer = None

    try:
        if not rows:
            # Empty result set — write a valid zero-row Parquet file with correct schema.
            # pa.table needs at least typed arrays; use string for all unknown columns.
            col_data = {col: pa.array([], type=pa.string()) for col in columns}
            table = pa.table(col_data)
            pq.write_table(table, buf, compression="snappy")
        else:
            for i in range(0, len(rows), CHUNK):
                batch = rows[i : i + CHUNK]
                col_data = {col: _parquet_column([r.get(col) for r in batch]) for col in columns}
                table = pa.table(col_data)
                if writer is None:
                    writer = pq.ParquetWriter(buf, table.schema, compression="snappy")
                writer.write_table(table)
    finally:
        if writer:
            writer.close()

    buf.seek(0)
    return buf.getvalue()


def _rows_to_csv(rows: list[dict], columns: list[str]) -> bytes:
    """Serialize rows to UTF-8 CSV bytes."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({
            col: ("" if row.get(col) is None else str(_as_json(row.get(col))))
            for col in columns
        })
    return buf.getvalue().encode("utf-8")


def _resolve_api(path: str):
    """
    Resolve a request path to a generated API config.
    Returns (api_config, record_id) or (None, None).

    NOTE on RLS (post-2026-06-01 rollout):
      This calls APIService.get_api_by_base_path() which uses the platform
      (bypass) engine intentionally — and that's correct. The api_proxy is
      hit by anonymous clients (no logged-in user_id at lookup time), and
      any base_path can be requested. The actual access control is the API's
      own auth_type check (_check_auth below) — API key, JWT, basic, or
      public — NOT row-level visibility on `generated_apis`.

      If this were routed through orbix_app + user_scoped_transaction, every
      API call would return 404 because there's no app.user_id to scope by.
      DO NOT change this to a user-scoped query without thinking through the
      anonymous-client access model.
    """
    base_path = f"/api/{path}"

    api = APIService.get_api_by_base_path(base_path)
    if api:
        return api, None

    if "/" in path:
        parts = path.rsplit("/", 1)
        parent_path = f"/api/{parts[0]}"
        api = APIService.get_api_by_base_path(parent_path)
        if api:
            return api, parts[1] or None   # a trailing slash is not a blank id

    return None, None


def _apply_deprecation_headers(resp, api: dict) -> None:
    """Add X-API-Deprecated and Sunset headers when the API is deprecated."""
    deprecated_at = api.get("deprecated_at")
    if not deprecated_at:
        return
    resp.headers["X-API-Deprecated"] = "true"
    resp.headers["X-API-Deprecated-Since"] = str(deprecated_at)[:10]  # YYYY-MM-DD
    resp.headers["Warning"] = '299 - "This API version is deprecated. Upgrade to the latest version."'


def _check_method(api, method: str):
    """Check if HTTP method is allowed for this API."""
    if method not in (api.get("enabled_methods") or []):
        return JSONResponse(
            {"error": f"Method {method} not allowed for this API"},
            status_code=405
        )
    return None


def _check_read_only(api, method: str):
    """
    If the API is flagged read-only, block all non-GET methods.
    Returns a 405 JSONResponse or None if the request is allowed.
    """
    if api.get("is_read_only") and method != "GET":
        return JSONResponse(
            {"error": "This API is read-only. Write operations are not permitted."},
            status_code=405,
        )
    return None


def _get_engine(api):
    """Get database engine from API config."""
    return get_user_database_engine(
        host=api["host"],
        port=api["port"],
        database=api["default_database"],
        username=api["username"],
        password=api["password"],
        db_type=api.get("db_type", "postgresql")
    )


def _log_request(
    request: Request, api, method: str, status_code: int, start_time: float,
    *, error_message: str = None, response_size: int = None,
    request_body: dict = None, api_key_id: int = None
):
    """Log API request to api_logs table (best-effort, never raises)."""
    try:
        elapsed_ms = int((time.time() - start_time) * 1000)
        engine = get_platform_engine()
        with engine.begin() as conn:
            conn.execute(
                text("""
                    INSERT INTO api_logs
                        (user_id, api_id, method, path, query_params, status_code,
                         response_time_ms, ip_address, user_agent,
                         request_body, error_message, response_size_bytes, api_key_id,
                         timestamp)
                    VALUES
                        (:user_id, :api_id, :method, :path, CAST(:query_params AS JSONB), :status_code,
                         :response_time_ms, :ip_address, :user_agent,
                         :request_body, :error_message, :response_size_bytes, :api_key_id,
                         NOW())
                """),
                {
                    "user_id": api.get("user_id") if api else None,
                    "api_id": api.get("id") if api else None,
                    "method": method,
                    "path": str(request.url.path),
                    "query_params": _loggable_params(request),
                    "status_code": status_code,
                    "response_time_ms": elapsed_ms,
                    "ip_address": _loggable_ip(request),
                    "user_agent": request.headers.get("user-agent"),
                    "request_body": None,  # Never log request bodies — PII/credential risk
                    "error_message": error_message,
                    "response_size_bytes": response_size,
                    "api_key_id": api_key_id,
                },
            )
    except Exception as e:
        # Type only: the message carries the parameters, which are the user's data.
        log.warning("api_logs insert failed: %s", type(e).__name__)


def _check_auth(request: Request, api: dict):
    """
    Validate authentication for a generated API request.
    Returns (None, api_key_id) if auth passes, or (JSONResponse, None) if it fails.
    """
    auth_type = api.get("auth_type", "none")

    if auth_type == "none":
        return None, None

    if auth_type == "api_key":
        api_key = request.headers.get("X-API-Key")
        if not api_key:
            return JSONResponse(
                {"error": "API key required. Pass via X-API-Key header."},
                status_code=401,
            ), None
        from app.services.api_key_service import APIKeyService
        key_record = APIKeyService.validate_key(api_key)
        if not key_record:
            return JSONResponse({"error": "Invalid or expired API key"}, status_code=401), None
        if key_record["user_id"] != api["user_id"]:
            return JSONResponse({"error": "API key not authorized for this API"}, status_code=403), None

        key_id    = key_record.get("id")
        rl_limit  = key_record.get("rate_limit_per_minute", 100)
        rl_ok, rl_reason = check_api_key_rate_limit(key_id, rl_limit)
        if not rl_ok:
            return JSONResponse(
                {"error": "Rate limit exceeded", "detail": rl_reason},
                status_code=429,
                headers={"Retry-After": "60"},
            ), None

        request.state.rl_key_id = key_id
        request.state.rl_limit  = rl_limit
        return None, key_id

    if auth_type == "jwt":
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return JSONResponse(
                {"error": "JWT token required. Pass via Authorization: Bearer <token>"},
                status_code=401,
            ), None
        token = auth_header[7:]
        from app.core.security import verify_jwt_token
        payload = verify_jwt_token(token)
        if not payload:
            return JSONResponse({"error": "Invalid or expired JWT token"}, status_code=401), None
        if payload.get("user_id") != api["user_id"]:
            return JSONResponse({"error": "Token not authorized for this API"}, status_code=403), None
        return None, None

    if auth_type == "basic":
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Basic "):
            return JSONResponse(
                {"error": "Basic auth required. Pass via Authorization: Basic <any>:<orbix_api_key>"},
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="OrbixAPI"'},
            ), None
        try:
            decoded = base64.b64decode(auth_header[6:]).decode("utf-8")
            _, api_key_value = decoded.split(":", 1)
        except Exception:
            return JSONResponse({"error": "Invalid Basic auth format"}, status_code=401), None

        from app.services.api_key_service import APIKeyService
        key_record = APIKeyService.validate_key(api_key_value)
        if not key_record:
            return JSONResponse({"error": "Invalid or expired API key"}, status_code=401), None
        if key_record["user_id"] != api["user_id"]:
            return JSONResponse({"error": "API key not authorized for this API"}, status_code=403), None

        key_id   = key_record.get("id")
        rl_limit = key_record.get("rate_limit_per_minute", 100)
        rl_ok, rl_reason = check_api_key_rate_limit(key_id, rl_limit)
        if not rl_ok:
            return JSONResponse(
                {"error": "Rate limit exceeded", "detail": rl_reason},
                status_code=429,
                headers={"Retry-After": "60"},
            ), None

        request.state.rl_key_id = key_id
        request.state.rl_limit  = rl_limit
        return None, key_id

    return JSONResponse({"error": f"Unsupported auth type: {auth_type}"}, status_code=500), None


# ---------------------------------------------------------------------------
# GET  /api/{path}
# ---------------------------------------------------------------------------

# Reading someone's database can take as long as the query timeout. API calls get
# their own threads, so that however many are slow, the pages still answer.
_API_THREADS = anyio.CapacityLimiter(40)


async def run_api_call(fn, *args):
    return await anyio.to_thread.run_sync(fn, *args, limiter=_API_THREADS)


@router.get("/{path:path}")
async def proxy_get(request: Request, path: str):
    """Handle GET requests — read data from user tables."""
    t0 = time.time()
    try:
        return await run_api_call(_proxy_get_impl, request, path, t0)
    except Exception as e:
        # Outer safety net — anything that escapes _proxy_get_impl (resolve,
        # auth, cache-lookup, anything pre-`try`) bubbled
        # up as Starlette's bare "Internal Server Error" plain-text page,
        # making prod failures impossible to diagnose without a local repro.
        # Now we log the full traceback + request context and return a
        # proper JSON 500 instead.
        import traceback as _tb
        log.error("proxy_get outer-catch failed (path=%s): %s\n%s",
                  path, type(e).__name__ + ": " + str(e), _tb.format_exc())
        return JSONResponse(
            {"error": "An internal error occurred"},
            status_code=500,
        )


def _proxy_get_impl(request: Request, path: str, t0: float):
    """Inner implementation — wrapped by proxy_get for top-level error catching."""
    api, record_id = _resolve_api(path)
    key_id = None

    if not api:
        _log_request(request, None, "GET", 404, t0, error_message="API not found")
        return JSONResponse({"error": "API not found"}, status_code=404)

    err = _check_method(api, "GET")
    if err:
        _log_request(request, api, "GET", 405, t0, error_message="Method GET not allowed")
        return err

    auth_err, key_id = _check_auth(request, api)
    if auth_err:
        _log_request(request, api, "GET", auth_err.status_code, t0, error_message="Authentication failed")
        return auth_err

    return serve_get(request, api, record_id, key_id, t0)


BAD_VALUE = "A value in the request does not fit its column's type"


class _BadRequest(Exception):
    """The request itself is wrong. The message goes to the caller."""


def _parse_list_params(params: dict, api: dict) -> dict:
    """
    Take paging, sorting, field and format options out of `params`, leaving only
    column filters. Raises _BadRequest.
    """
    MAX_PAGE_SIZE = 1000
    MAX_PAGE = 1_000_000  # guards against massive offsets via page=huge

    raw_page     = params.pop("page", None)
    raw_per_page = params.pop("per_page", None)
    raw_limit    = params.pop("limit", None)
    raw_offset   = params.pop("offset", None)
    try:
        if raw_page is not None:
            page = int(raw_page)
            if page < 1:
                raise _BadRequest(f"'page' must be a positive integer (got: {raw_page})")
            page = min(page, MAX_PAGE)
            limit = int(raw_per_page) if raw_per_page is not None else 100
            if limit < 1:
                raise _BadRequest("'per_page' must be a positive integer")
            limit  = min(limit, MAX_PAGE_SIZE)
            offset = (page - 1) * limit
        else:
            limit  = int(raw_limit)  if raw_limit  is not None else 100
            offset = int(raw_offset) if raw_offset is not None else 0
            if limit < 1:
                raise _BadRequest("'limit' must be a positive integer")
            if offset < 0:
                raise _BadRequest("'offset' must be non-negative")
            limit = min(limit, MAX_PAGE_SIZE)
            page  = (offset // limit) + 1   # logical page, for meta
    except ValueError as exc:
        raise _BadRequest(f"Invalid pagination parameter: {exc}")

    # Accept both roadmap-spec names and original names (aliases)
    order_by = params.pop("order_by", None) or params.pop("sort", None)
    fields   = params.pop("fields", None)   or params.pop("columns", None)
    fmt      = params.pop("format", api.get("default_format", "json")).lower()
    allowed  = api.get("allowed_columns")

    # Hardened (security): must be a safe identifier AND must be in the API's
    # allowed_columns when one is configured. Without these checks,
    # `?order_by=password_hash` could let an attacker order rows by a hidden
    # column and infer values via blind enumeration.
    descending = False
    if order_by:
        descending = order_by.startswith("-")
        order_by = order_by[1:] if descending else order_by
        if not _is_safe_identifier(order_by):
            raise _BadRequest(f"Invalid order_by column name: '{order_by}'")
        if allowed and order_by not in allowed:
            raise _BadRequest(f"Sort column '{order_by}' is not allowed for this API")

    columns = allowed
    if fields:
        requested = [f.strip() for f in fields.split(",") if f.strip()]
        if allowed:
            requested = [c for c in requested if c in allowed]
        bad = [c for c in requested if not _is_safe_identifier(c)]
        if bad:
            raise _BadRequest(f"Invalid field name(s): {bad}")
        columns = requested or allowed

    return {"page": page, "limit": limit, "offset": offset, "order_by": order_by,
            "descending": descending, "columns": columns, "format": fmt}


def _read_snapshot(api: dict, opts: dict):
    """
    (rows, columns, total, headers) from the scheduled snapshot, or None to read
    live. The caller has checked there is no filter or sort: only the database
    knows its own collation and where it puts nulls.
    """
    from app.core.redis_client import get_snapshot, get_snapshot_meta
    cached = get_snapshot(api["id"])
    if cached is None:
        return None
    source = opts["columns"] or (list(cached[0]) if cached else None)
    if not source or (cached and not set(source) <= set(cached[0])):
        return None
    aliases = (api.get("column_aliases") or {}) if opts["columns"] else {}
    names = {c: aliases.get(c) or c for c in source}
    window = cached[opts["offset"]: opts["offset"] + opts["limit"]]
    return (
        [{names[c]: r.get(c) for c in source} for r in window],
        list(names.values()),
        len(cached),
        {"X-Cache": "HIT",
         "X-Cache-Refreshed-At": (get_snapshot_meta(api["id"]) or {}).get("refreshed_at", "")},
    )


def _blame_request(exc: DBAPIError, engine, fq_table: str, columns: set, has_values: bool):
    """
    Why the request caused this database error, or None if it did not.

    Drivers disagree on error codes, so ask the table: if it can still be read,
    it is the columns or values we were sent that are wrong.
    """
    try:
        with engine.connect() as conn:
            known = set(conn.execute(text(f"SELECT * FROM {fq_table} WHERE 1=0")).keys())
    except Exception:
        return None
    unknown = sorted(columns - known)
    if unknown:
        return f"Unknown column: {', '.join(unknown)}"
    if has_values and not exc.connection_invalidated:
        return BAD_VALUE
    return None


def explain_failure(e: Exception, query_started, engine, fq_table: str, columns: set, has_values: bool):
    """(status, message) for a query that failed, or None if it is ours to answer for."""
    if not query_started or not isinstance(e, DBAPIError):
        return None
    limit_s = settings.query_timeout_seconds
    # Every database words its timeout differently; the clock does not.
    if limit_s and time.monotonic() - query_started >= limit_s * 0.95:
        return 504, f"The database took longer than {limit_s} seconds"
    reason = _blame_request(e, engine, fq_table, columns, has_values)
    return (400, reason) if reason else None


def serve_get(request: Request, api: dict, record_id, key_id, t0: float):
    """
    Read from a resolved API. The caller has ALREADY authorised the request:
    _check_auth for REST, the agent key's database list for /mcp.
    """
    def fail(status: int, error: str, detail: str = None):
        _log_request(request, api, "GET", status, t0, error_message=detail or error, api_key_id=key_id)
        return JSONResponse({"error": error}, status_code=status)

    def finish(resp):
        _apply_deprecation_headers(resp, api)
        apply_rate_limit_headers(request, resp)
        _log_request(request, api, "GET", 200, t0, response_size=len(resp.body), api_key_id=key_id)
        return resp

    query_started = None
    used_columns, has_values = set(), record_id is not None
    try:
        db_type  = api.get("db_type", "postgresql")
        driver   = get_sql_driver(db_type)
        q        = driver.quote
        fq_table = driver.qualified_table(api["schema_name"], api["table_name"])

        # ── Single record by ID ──────────────────────────────────────────────
        if record_id is not None:
            select_cols = _build_select_with_aliases(
                driver, api.get("allowed_columns"), api.get("column_aliases")
            )
            engine  = _get_engine(api)
            pk_cols = driver.get_primary_key(engine, api["schema_name"], api["table_name"])
            if not pk_cols:
                return fail(400, "Table has no primary key")
            check_value = driver.value_checker(engine, api["schema_name"], api["table_name"])
            if check_value:
                try:
                    record_id = check_value(pk_cols[0], record_id)
                except ValueError:
                    raise _BadRequest(BAD_VALUE)
            with engine.connect() as conn:
                query_started = time.monotonic()
                result  = conn.execute(
                    text(f"SELECT {select_cols} FROM {fq_table} WHERE {q(pk_cols[0])} = :pk_val"),
                    {"pk_val": record_id}
                )
                columns = list(result.keys())
                decoders = driver.decoders(result)
                row = result.fetchone()
            if not row:
                return fail(404, "Record not found")
            return finish(JSONResponse(_row_to_dict(row, columns, decoders)))

        # ── List with filtering, sorting, pagination ─────────────────────────
        filters = dict(request.query_params)
        opts = _parse_list_params(filters, api)
        limit, offset, order_by = opts["limit"], opts["offset"], opts["order_by"]

        found = None
        if not filters and not order_by:
            try:
                found = _read_snapshot(api, opts)
            except Exception as e:
                log.warning(f"[Cache] Error for api_id={api['id']}: {e} — falling back to live query")

        if found:
            rows, columns, total_rows, headers = found
        else:
            headers = {}
            engine = _get_engine(api)
            where_sql, bind, where_err = _build_where(
                q, filters, db_type, allowed_columns=api.get("allowed_columns"),
                check_value=driver.value_checker(engine, api["schema_name"], api["table_name"]) if filters else None,
            )
            if where_err:
                raise _BadRequest(where_err)

            used_columns = {_parse_filter_param(k)[0] for k in filters} | set(opts["columns"] or [])
            if order_by:
                used_columns.add(order_by)
            has_values = bool(bind or offset)

            data_query = (
                f"SELECT {_build_select_with_aliases(driver, opts['columns'], api.get('column_aliases'))} "
                f"FROM {fq_table}{where_sql}"
            )
            if order_by:
                data_query += f" ORDER BY {q(order_by)} {'DESC' if opts['descending'] else 'ASC'}"
            elif driver.needs_order_for_pagination():
                data_query += " ORDER BY (SELECT NULL)"
            data_query += " " + driver.build_pagination(limit, offset)

            with engine.connect() as conn:
                query_started = time.monotonic()
                total_rows = conn.execute(
                    text(f"SELECT COUNT(*) FROM {fq_table}{where_sql}"), bind
                ).scalar() or 0
                query_started = time.monotonic()
                result  = conn.execute(text(data_query), {**bind, "limit": limit, "offset": offset})
                columns = list(result.keys())
                decoders = driver.decoders(result)
                rows    = [_row_to_dict(row, columns, decoders) for row in result.fetchall()]

        headers["X-Total-Count"] = str(total_rows)
        safe_filename = _sanitize_filename(api["table_name"])

        if opts["format"] == "parquet":
            return finish(Response(
                content=_rows_to_parquet(rows, columns),
                media_type="application/octet-stream",
                headers={**headers, "Content-Disposition": f'attachment; filename="{safe_filename}.parquet"'},
            ))
        if opts["format"] == "csv":
            return finish(Response(
                content=_rows_to_csv(rows, columns),
                media_type="text/csv; charset=utf-8",
                headers={**headers, "Content-Disposition": f'attachment; filename="{safe_filename}.csv"'},
            ))
        return finish(JSONResponse({
            "data": rows,
            "meta": {
                "total":    total_rows,
                "page":     opts["page"],
                "per_page": limit,
                "offset":   offset,
                "returned": len(rows),
                "has_more": (offset + len(rows)) < total_rows,
            },
        }, headers=headers))

    except _BadRequest as e:
        return fail(400, str(e))
    except Exception as e:
        # engine and fq_table exist only once a query has started.
        known = query_started and explain_failure(e, query_started, engine, fq_table, used_columns, has_values)
        if known:
            return fail(*known, detail=str(e) if known[0] == 504 else None)
        return fail(500, "An internal error occurred", detail=str(e))


# ---------------------------------------------------------------------------
# POST / PUT / PATCH / DELETE  /api/{path}  — ALL write verbs rejected globally
# ---------------------------------------------------------------------------
# OrbixAPI is a strictly read-only analytics layer. Per the product hard rule
# in CLAUDE.md ("Never add write APIs"), every write verb is refused with 405
# regardless of any per-API config. This is defense-in-depth: a stray DB row
# with POST in enabled_methods cannot re-enable writes against the user's DB.
# All previous INSERT/build_insert logic has been removed.

@router.post("/{path:path}")
@router.put("/{path:path}")
@router.patch("/{path:path}")
@router.delete("/{path:path}")
def proxy_write_blocked(request: Request, path: str):
    """Reject every write verb. OrbixAPI never mutates a user's database."""
    t0 = time.time()
    method = request.method
    api, _ = _resolve_api(path)
    if not api:
        _log_request(request, None, method, 404, t0, error_message="API not found")
        return JSONResponse({"error": "API not found"}, status_code=404)
    _log_request(request, api, method, 405, t0,
                 error_message="Write methods are not supported (read-only product)")
    return JSONResponse(
        {"error": "OrbixAPI is read-only. Write operations are not supported."},
        status_code=405,
        headers={"Allow": "GET"},
    )
