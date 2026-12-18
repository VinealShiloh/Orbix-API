# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — GraphQL Proxy Routes
Serves a per-user GraphQL API at /graphql/{username}.

Each user's published REST APIs become queryable GraphQL types.
The schema is built lazily on first request and cached for 60 seconds.

Auth:
  - Unauthenticated if the underlying APIs allow public access.
  - Pass X-API-Key header to authenticate (same key as REST API).
  - The key is validated against the user's key store; the user_id must
    match the username owner.  This mirrors REST auth enforcement.

Endpoints:
  POST /graphql/{username}         — execute a GraphQL query / mutation
  GET  /graphql/{username}/schema  — return GraphQL SDL (introspection-friendly)

Usage (curl):
  curl -X POST https://your-host/graphql/{username} \\
    -H "Content-Type: application/json" \\
    -H "X-API-Key: orbix_..." \\
    -d '{"query": "{ users(limit: 5) { id name email } }"}'
"""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.services.graphql_service import execute_query, get_schema
from app.core.engine import get_platform_engine
from sqlalchemy import text

router = APIRouter()


def _get_user_id_by_username(username: str) -> int | None:
    """Look up the platform user_id for a given username string."""
    try:
        engine = get_platform_engine()
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT id FROM users WHERE username = :username"),
                {"username": username.lower()},
            ).fetchone()
        return row[0] if row else None
    except Exception:
        return None


def _check_graphql_auth(request: Request, owner_user_id: int) -> JSONResponse | None:
    """
    Validate X-API-Key (if present) and ensure it belongs to *owner_user_id*.
    Returns a JSONResponse error or None if auth passes.
    Public endpoints (no key) pass through — the individual API's auth_type
    is checked at resolver level for per-table enforcement.
    """
    api_key = request.headers.get("X-API-Key")
    if not api_key:
        return None  # public access — resolvers may still enforce auth per-table

    from app.services.api_key_service import APIKeyService
    key_record = APIKeyService.validate_key(api_key)
    if not key_record:
        return JSONResponse({"errors": [{"message": "Invalid or expired API key"}]}, status_code=401)
    if key_record["user_id"] != owner_user_id:
        return JSONResponse({"errors": [{"message": "API key not authorized for this user's GraphQL endpoint"}]}, status_code=403)

    # Store rate limit context for future middleware use
    request.state.rl_key_id = key_record.get("id")
    request.state.rl_limit  = key_record.get("rate_limit_per_minute", 100)
    return None


# ---------------------------------------------------------------------------
# POST /graphql/{username}  — execute query
# ---------------------------------------------------------------------------

@router.post("/{username}")
async def graphql_endpoint(username: str, request: Request):
    """Execute a GraphQL query against the user's published APIs."""

    # 1. Resolve owner
    owner_id = _get_user_id_by_username(username)
    if owner_id is None:
        return JSONResponse(
            {"errors": [{"message": f"User '{username}' not found"}]},
            status_code=404,
        )

    # 2. Auth check
    auth_err = _check_graphql_auth(request, owner_id)
    if auth_err:
        return auth_err

    # 3. Parse request body
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            {"errors": [{"message": "Request body must be valid JSON"}]},
            status_code=400,
        )

    query          = body.get("query", "")
    variables      = body.get("variables") or {}
    operation_name = body.get("operationName")

    if not query or not query.strip():
        return JSONResponse(
            {"errors": [{"message": "'query' field is required"}]},
            status_code=400,
        )

    # 4. Execute
    try:
        result = execute_query(username, query, variables, operation_name)
    except Exception as e:
        print(f"[graphql] execution error for {username}: {e}")
        return JSONResponse(
            {"errors": [{"message": "GraphQL execution error. Check server logs for details."}]},
            status_code=500,
        )

    # 5. HTTP status: 200 even if there are GraphQL-level errors (spec §7.1.2)
    return JSONResponse(result, status_code=200)


# ---------------------------------------------------------------------------
# GET /graphql/{username}/schema  — SDL introspection text
# ---------------------------------------------------------------------------

@router.get("/{username}/schema")
async def graphql_schema(username: str, request: Request):
    """Return the GraphQL SDL (schema definition language) for this user.

    Requires a valid X-API-Key — the schema reveals table/column names which
    must not be accessible to unauthenticated callers.
    """

    owner_id = _get_user_id_by_username(username)
    if owner_id is None:
        return JSONResponse(
            {"error": f"User '{username}' not found"},
            status_code=404,
        )

    # Schema endpoint always requires authentication — it leaks structural info.
    api_key = request.headers.get("X-API-Key")
    if not api_key:
        return JSONResponse(
            {"errors": [{"message": "X-API-Key header is required to access the schema"}]},
            status_code=401,
        )

    auth_err = _check_graphql_auth(request, owner_id)
    if auth_err:
        return auth_err

    try:
        from graphql import print_schema
        schema = get_schema(username)
        sdl = print_schema(schema)
    except Exception as e:
        print(f"[graphql_schema] error for {username}: {e}")
        return JSONResponse({"error": "Failed to generate schema"}, status_code=500)

    return PlainTextResponse(sdl, media_type="text/plain; charset=utf-8")


# ---------------------------------------------------------------------------
# GET /graphql/{username}  — playground hint
# ---------------------------------------------------------------------------

@router.get("/{username}")
async def graphql_playground_hint(username: str):
    """Redirect browsers to POST instructions (no Playground in production)."""
    return JSONResponse(
        {
            "endpoint":  f"/graphql/{username}",
            "method":    "POST",
            "content_type": "application/json",
            "body_example": {
                "query": "{ _ping }",
                "variables": {},
            },
            "schema_url": f"/graphql/{username}/schema",
            "docs": "https://graphql.org/learn/queries/",
        }
    )
