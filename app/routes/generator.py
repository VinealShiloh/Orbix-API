# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - API Generator Routes
Endpoints for generating APIs from database tables
"""

import json
import logging

from fastapi import APIRouter, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from typing import Optional
from app.services.api_service import APIService
from app.services.connection_service import ConnectionService
from app.services.api_key_service import APIKeyService
from app.services.openapi_service import OpenAPIService
from app.middleware.session import require_auth
from app.core.engine import get_platform_engine
from app.core.config import settings
from sqlalchemy import text

router = APIRouter()
from app.core.templates import templates
log = logging.getLogger("orbixapi")


@router.get("/", response_class=HTMLResponse)
@router.get("", response_class=HTMLResponse)
async def generator_page(request: Request):
    """Display API generator page with existing APIs and table browser"""
    try:
        user = require_auth(request)

        # Get all user connections
        connections = ConnectionService.get_user_connections(user["id"])

        # Get existing APIs + attach 30-day usage stats to each
        apis = APIService.get_user_apis(user["id"])
        stats_map = APIService.get_user_api_stats(user["id"])
        for api in apis:
            api["stats"] = stats_map.get(api["id"], {})

        # Get API keys for the API Keys tab
        keys = APIKeyService.list_keys(user["id"])

        # Get query params for pre-fill
        connection_id = request.query_params.get("connection_id")
        schema = request.query_params.get("schema")
        table = request.query_params.get("table")

        return templates.TemplateResponse(
            "generator/index.html",
            {
                "request": request,
                "user": user,
                "connections": connections,
                "apis": apis,
                "keys": keys,
                "preselect_connection": int(connection_id) if connection_id else None,
                "preselect_schema": schema,
                "preselect_table": table,
                "environment": settings.environment,
            }
        )

    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    except Exception:
        # Log traceback and re-raise so the real error surfaces instead
        # of silently bouncing to /auth/login (which sends an authed
        # user back to /dashboard/ — the "click APIs does nothing" bug).
        import traceback
        traceback.print_exc()
        raise


@router.get("/schemas/{connection_id}")
async def get_schemas(request: Request, connection_id: int):
    """Get schemas for a connection (AJAX)"""
    try:
        user = require_auth(request)
        
        schemas = ConnectionService.get_connection_schemas(connection_id, user["id"])
        
        return JSONResponse({
            "success": True,
            "schemas": schemas
        })
    
    except HTTPException:
        return JSONResponse({
            "success": False,
            "message": "Authentication required"
        }, status_code=401)
    except Exception as e:
        print(f"❌ Error in get_schemas: {e}")
        return JSONResponse({
            "success": False,
            "message": "Failed to fetch schemas. Check server logs for details."
        }, status_code=500)


@router.get("/tables/{connection_id}/{schema}")
async def get_tables(request: Request, connection_id: int, schema: str):
    """Get tables for a schema (AJAX)"""
    try:
        user = require_auth(request)
        
        tables = ConnectionService.get_schema_tables(connection_id, user["id"], schema)
        
        return JSONResponse({
            "success": True,
            "tables": [table["table_name"] for table in tables]
        })
    
    except HTTPException:
        return JSONResponse({
            "success": False,
            "message": "Authentication required"
        }, status_code=401)
    except Exception as e:
        print(f"❌ Error in get_tables: {e}")
        return JSONResponse({
            "success": False,
            "message": "Failed to fetch tables. Check server logs for details."
        }, status_code=500)


@router.get("/metadata/{connection_id}/{schema}/{table}")
async def get_table_metadata(
    request: Request,
    connection_id: int,
    schema: str,
    table: str
):
    """Get table metadata (AJAX)"""
    try:
        user = require_auth(request)
        
        metadata = APIService.get_table_metadata(
            connection_id, user["id"], schema, table
        )

        if metadata and metadata.get("columns") is not None:
            # Cache metadata snapshot (best-effort)
            try:
                from app.services.etl_service import ETLService
                ETLService.scan_table(connection_id, user["id"], schema, table)
            except Exception:
                pass  # ETL caching should never block the response

            # Generate suggested API name, version, and versioned path
            api_name    = APIService.generate_api_name(table)
            next_version = APIService.get_next_version(user["id"], connection_id, schema, table)
            base_path   = APIService.generate_base_path(table, username=user["username"], version=next_version)

            return JSONResponse({
                "success":            True,
                "metadata":           metadata,
                "suggested_api_name": api_name,
                "suggested_base_path": base_path,
                "next_version":       next_version,
            })
        else:
            msg = metadata.get("message") if metadata else "Driver returned no metadata — check server logs"
            print(f"❌ get_table_metadata returned empty for connection={connection_id} schema={schema} table={table}: {msg}")
            return JSONResponse({
                "success": False,
                "message": msg or "Could not fetch table metadata"
            }, status_code=500)
    
    except HTTPException:
        return JSONResponse({
            "success": False,
            "message": "Authentication required"
        }, status_code=401)
    except Exception as e:
        print(f"❌ Error in get_table_metadata: {e}")
        return JSONResponse({
            "success": False,
            "message": "Failed to fetch table metadata. Check server logs for details."
        }, status_code=500)


@router.post("/create")
async def create_api(
    request: Request,
    connection_id: int = Form(...),
    schema_name: str = Form(...),
    table_name: str = Form(...),
    api_name: str = Form(...),
    base_path: str = Form(...),
    version: int = Form(1),
    auth_type: str = Form("api_key"),
    column_spec: Optional[str] = Form(None),
    default_format: str = Form("json"),
    graphql_enabled: Optional[str] = Form(None),
):
    """Create a new API"""
    try:
        user = require_auth(request)

        # ── Connection ownership check (prevent IDOR) ───────────────────────
        # A tampered form could pass another user's connection_id; without this
        # check the API would be created against that user's DB. Validate the
        # caller actually owns this connection before going further.
        if not ConnectionService.get_connection_by_id(connection_id, user["id"]):
            return RedirectResponse(
                url="/generator?error=Invalid+or+unauthorized+connection",
                status_code=302,
            )

        # Parse the column_spec from the modal's hidden input.
        #
        # Wire format (JSON object): {original_col_name: alias_or_null, ...}
        #   - Empty / absent  → allowed_columns=None, column_aliases=None
        #     (collapsed-state default: all columns exposed, no renames)
        #   - Object present  → allowed_columns = list of keys
        #                        column_aliases = {k: v for k,v in spec if v}
        #
        # `as alias` syntax in the manual-entry textarea is parsed client-side
        # into this JSON shape before submit — the server only sees JSON.
        allowed_columns: Optional[list[str]] = None
        column_aliases: Optional[dict[str, str]] = None
        if column_spec and column_spec.strip():
            try:
                spec = json.loads(column_spec)
            except json.JSONDecodeError:
                spec = None
            if isinstance(spec, dict) and spec:
                # Validate keys (column names) — same identifier safety the proxy uses.
                import re as _re
                _safe = _re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
                cleaned = {
                    k.strip(): (v.strip() if isinstance(v, str) and v.strip() else None)
                    for k, v in spec.items()
                    if isinstance(k, str) and _safe.match(k.strip())
                }
                # Aliases must also be safe identifiers (or absent).
                cleaned = {
                    k: (v if v is None or _safe.match(v) else None)
                    for k, v in cleaned.items()
                }
                if cleaned:
                    allowed_columns = list(cleaned.keys())
                    aliases_only = {k: v for k, v in cleaned.items() if v}
                    column_aliases = aliases_only or None

        # Orbix serves GET and refuses every other verb in the transport
        # layer. The form used to offer POST, PUT and DELETE and this handler
        # stored whatever arrived, so a declaration could claim a write method
        # that was then refused on every call -- and the generated OpenAPI
        # spec advertised it. There is nothing to choose here: a declaration
        # is GET. Removed 2026-12-14, see DECISIONS.md.
        enabled_methods = ["GET"]
        
        # Clamp version to a sane range
        version = max(1, min(version, 9999))

        # Normalize base_path — the modal renders /api/ as a decorative chip
        # outside the input, so the form submits just "user/table/v1". The
        # proxy resolves by full "/api/..." path, so we re-attach the prefix
        # here. Accepts both forms to stay idempotent.
        base_path = "/api/" + base_path.strip().lstrip("/").removeprefix("api/")

        # Create API
        api = APIService.create_api(
            user_id=user["id"],
            connection_id=connection_id,
            api_name=api_name,
            schema_name=schema_name,
            table_name=table_name,
            base_path=base_path,
            enabled_methods=enabled_methods,
            auth_type=auth_type,
            allowed_columns=allowed_columns,
            default_format=default_format,
            version=version,
            graphql_enabled=bool(graphql_enabled),
            column_aliases=column_aliases,
        )

        # Auto-deprecate older versions of the same table when a new version is published
        if version > 1:
            deprecated = APIService.deprecate_older_versions(
                user_id=user["id"],
                connection_id=connection_id,
                schema_name=schema_name,
                table_name=table_name,
                current_version=version,
            )
            if deprecated:
                print(f"[versioning] Auto-deprecated {deprecated} older version(s) of {schema_name}.{table_name} for user {user['id']}")

        # Redirect to success page
        return RedirectResponse(
            url=f"/generator/success?api_id={api['id']}",
            status_code=302
        )
    
    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    
    except ValueError as e:
        # API already exists or validation error
        connections = ConnectionService.get_user_connections(user["id"])
        apis = APIService.get_user_apis(user["id"])
        return templates.TemplateResponse(
            "generator/index.html",
            {
                "request": request,
                "user": user,
                "connections": connections,
                "apis": apis,
                "error": str(e),
                "connection_id": connection_id,
                "schema_name": schema_name,
                "table_name": table_name,
                "api_name": api_name,
                "base_path": base_path
            },
            status_code=400
        )

    except Exception as e:
        # Log the FULL traceback so the deploy log tells us exactly which
        # line raised. Previously only str(e) was printed, which made
        # "An unexpected error" impossible to diagnose from prod without a
        # repro. The traceback stays server-side; the user still sees the
        # generic message (we don't leak internals).
        import traceback as _tb
        log.error("create_api failed (user=%s, conn=%s, table=%s.%s, api=%s): %s\n%s",
                  user.get("id") if user else "?",
                  connection_id, schema_name, table_name, api_name,
                  type(e).__name__ + ": " + str(e),
                  _tb.format_exc())
        connections = ConnectionService.get_user_connections(user["id"])
        apis = APIService.get_user_apis(user["id"])
        return templates.TemplateResponse(
            "generator/index.html",
            {
                "request": request,
                "user": user,
                "connections": connections,
                "apis": apis,
                "error": "An unexpected error occurred. Please try again or contact support.",
                "connection_id": connection_id,
                "schema_name": schema_name,
                "table_name": table_name,
                "api_name": api_name,
                "base_path": base_path
            },
            status_code=500
        )


@router.get("/success", response_class=HTMLResponse)
async def success_page(request: Request):
    """Display API generation success page"""
    try:
        user = require_auth(request)
        
        api_id = request.query_params.get("api_id")
        if not api_id:
            return RedirectResponse(url="/generator", status_code=302)
        
        # Get API details
        api = APIService.get_api_by_id(int(api_id), user["id"])
        
        if not api:
            return RedirectResponse(url="/generator", status_code=302)
        
        return templates.TemplateResponse(
            "generator/success.html",
            {
                "request": request,
                "user": user,
                "api": api
            }
        )
    
    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    except Exception:
        import traceback
        traceback.print_exc()
        # Success page failure isn't fatal for the user — the API was
        # already created. Bounce back to /generator so they see their
        # new API in the list. Traceback stays in logs.
        return RedirectResponse(url="/generator", status_code=302)


@router.post("/{api_id}/toggle")
async def toggle_api(request: Request, api_id: int):
    """Toggle an API's active/inactive status"""
    try:
        user = require_auth(request)

        new_status = APIService.toggle_api_status(api_id, user["id"])
        if new_status is None:
            return RedirectResponse(
                url="/generator?error=API not found",
                status_code=302
            )

        label = "activated" if new_status else "deactivated"
        return RedirectResponse(
            url=f"/generator?success=API {label} successfully",
            status_code=302
        )

    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    except Exception:
        import traceback
        traceback.print_exc()
        return RedirectResponse(
            url="/generator?error=Failed+to+update+API+status",
            status_code=302
        )


@router.post("/{api_id}/toggle-deprecated")
async def toggle_deprecated(request: Request, api_id: int):
    """Toggle an API's deprecated flag (AJAX — returns JSON)"""
    try:
        user = require_auth(request)
        new_state = APIService.toggle_deprecated(api_id, user["id"])
        if new_state is None:
            return JSONResponse({"error": "API not found"}, status_code=404)
        return JSONResponse({"deprecated": new_state})
    except HTTPException:
        return JSONResponse({"error": "Authentication required"}, status_code=401)
    except Exception:
        import traceback
        traceback.print_exc()
        return JSONResponse({"error": "Failed to toggle deprecation"}, status_code=500)


@router.post("/{api_id}/toggle-read-only")
async def toggle_read_only(request: Request, api_id: int):
    """Toggle an API's read-only flag (AJAX — returns JSON)"""
    try:
        user = require_auth(request)

        new_value = APIService.toggle_read_only(api_id, user["id"])
        if new_value is None:
            return JSONResponse({"success": False, "error": "API not found"}, status_code=404)

        return JSONResponse({"success": True, "is_read_only": new_value})

    except HTTPException:
        return JSONResponse({"success": False, "error": "Authentication required"}, status_code=401)
    except Exception:
        import traceback
        traceback.print_exc()
        return JSONResponse({"success": False, "error": "Failed to update read-only setting"}, status_code=500)


@router.post("/{api_id}/delete")
async def delete_api(request: Request, api_id: int):
    """Delete a generated API"""
    try:
        user = require_auth(request)

        api = APIService.get_api_by_id(api_id, user["id"])
        if not api:
            return RedirectResponse(
                url="/generator?error=API not found",
                status_code=302
            )

        api_name = api["api_name"]
        success = APIService.delete_api(api_id, user["id"])

        if success:
            return RedirectResponse(
                url=f"/generator?success=API '{api_name}' deleted successfully",
                status_code=302
            )
        else:
            return RedirectResponse(
                url="/generator?error=Failed to delete API",
                status_code=302
            )

    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return RedirectResponse(
            url=f"/generator?error={str(e)}",
            status_code=302
        )


@router.get("/{api_id}/openapi.json")
async def export_openapi(request: Request, api_id: int):
    """
    Download an OpenAPI 3.0 spec JSON file for a generated API.
    Includes column types (from table_metadata_cache), all filter params,
    pagination params, format enum, and security scheme if auth_type == api_key.
    """
    try:
        user = require_auth(request)

        api = APIService.get_api_by_id(api_id, user["id"])
        if not api:
            return JSONResponse({"error": "API not found"}, status_code=404)

        # Fetch column metadata from cache (best-effort — empty list if miss)
        columns: list[dict] = []
        try:
            engine = get_platform_engine()
            with engine.connect() as conn:
                row = conn.execute(
                    text("""
                        SELECT columns
                        FROM table_metadata_cache
                        WHERE connection_id = :conn_id
                        AND   schema_name   = :schema
                        AND   table_name    = :table
                        LIMIT 1
                    """),
                    {
                        "conn_id": api["connection_id"],
                        "schema":  api["schema_name"],
                        "table":   api["table_name"],
                    }
                ).fetchone()
                if row and row[0]:
                    raw = row[0]
                    columns = raw if isinstance(raw, list) else json.loads(raw)
        except Exception as col_err:
            print(f"⚠️  Could not fetch column metadata for OpenAPI spec: {col_err}")

        # Build base URL from request (scheme + host)
        base_url = str(request.base_url).rstrip("/")

        spec = OpenAPIService.generate_spec(api, columns, base_url)

        # Sanitize filename
        safe_name = api["api_name"].lower().replace(" ", "-")
        safe_name = "".join(c if c.isalnum() or c in "-_" else "-" for c in safe_name)
        filename = f"{safe_name}-v{api.get('version', 1)}-openapi.json"

        return Response(
            content=json.dumps(spec, indent=2, default=str),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    except HTTPException:
        return JSONResponse({"error": "Authentication required"}, status_code=401)
    except Exception as e:
        print(f"❌ Error in export_openapi: {e}")
        return JSONResponse({"error": "Failed to generate OpenAPI spec"}, status_code=500)