# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Database Connection Routes
Endpoints for managing database connections
"""
import ipaddress
import socket
from fastapi import APIRouter, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from typing import Optional
from app.services.connection_service import ConnectionService
from app.middleware.session import require_auth
from app.core.config import settings
from app.drivers import get_all_drivers


# ── DB display catalog ────────────────────────────────────────────────────
# Per-driver UI metadata (logo + tagline + description). Used by the
# /connections "Add New" tile catalog. Kept in this module instead of a
# separate file because connections.py is the only consumer — the
# /data-sources page that used to render it was folded in.
DB_INFO: dict[str, dict] = {
    "postgresql": {
        "tagline": "Advanced SQL",
        "description": "The world's most advanced open source relational database. Perfect for complex queries and data integrity.",
        "logo_url": "https://cdn.jsdelivr.net/gh/devicons/devicon/icons/postgresql/postgresql-original.svg",
    },
    "mysql": {
        "tagline": "Open Source Classic",
        "description": "The most popular open source database. Reliable, fast, and widely supported across platforms.",
        "logo_url": "https://cdn.jsdelivr.net/gh/devicons/devicon/icons/mysql/mysql-original.svg",
    },
    "sqlserver": {
        "tagline": "Enterprise Grade",
        "description": "Microsoft's enterprise relational database. Powerful analytics and seamless Windows integration.",
        "logo_url": "https://cdn.jsdelivr.net/gh/devicons/devicon/icons/microsoftsqlserver/microsoftsqlserver-plain.svg",
    },
    # Cloud connectors — Tier 1
    # Icons: devicons for colored SVGs; GitHub org avatars for newer services;
    # simple-icons (npm CDN) for monochrome logos that work with dark:invert.
    "supabase": {
        "tagline": "Cloud Postgres",
        "description": "Supabase managed PostgreSQL. SSL enforced. Supports both direct (5432) and pooled (6543) ports.",
        "logo_url": "https://cdn.jsdelivr.net/gh/devicons/devicon/icons/supabase/supabase-original.svg",
    },
    "neon": {
        "tagline": "Serverless Postgres",
        "description": "Neon serverless PostgreSQL with branching. Always-on SSL, pay-per-compute-second.",
        "logo_url": "https://avatars.githubusercontent.com/u/77690634?s=200&v=4",
    },
    "rds_postgres": {
        "tagline": "AWS Managed",
        "description": "Amazon RDS for PostgreSQL. Managed, multi-AZ, automatic backups. SSL required.",
        "logo_url": "https://cdn.jsdelivr.net/npm/simple-icons@latest/icons/amazonaws.svg",
    },
    "cloudsql_postgres": {
        "tagline": "GCP Managed",
        "description": "Google Cloud SQL for PostgreSQL. Fully managed, VPC-native, automatic failover. SSL required.",
        "logo_url": "https://cdn.jsdelivr.net/gh/devicons/devicon/icons/googlecloud/googlecloud-original.svg",
    },
    "planetscale": {
        "tagline": "Serverless MySQL",
        "description": "PlanetScale serverless MySQL with branching and non-blocking schema changes. SSL required.",
        "logo_url": "https://avatars.githubusercontent.com/u/50248895?s=200&v=4",
    },
    "rds_mysql": {
        "tagline": "AWS Managed",
        "description": "Amazon RDS for MySQL. Managed, automated backups, read replicas. SSL required.",
        "logo_url": "https://cdn.jsdelivr.net/npm/simple-icons@latest/icons/amazonaws.svg",
    },
    "cloudsql_mysql": {
        "tagline": "GCP Managed",
        "description": "Google Cloud SQL for MySQL. Fully managed with automatic storage increases. SSL required.",
        "logo_url": "https://cdn.jsdelivr.net/gh/devicons/devicon/icons/googlecloud/googlecloud-original.svg",
    },
    "azure_sql": {
        "tagline": "Azure Managed",
        "description": "Azure SQL Database — Microsoft's cloud SQL Server. Encrypted connections enforced.",
        "logo_url": "https://cdn.jsdelivr.net/gh/devicons/devicon/icons/azure/azure-original.svg",
    },
    "clickhouse": {
        "tagline": "Columnar OLAP",
        "description": "ClickHouse blazing-fast columnar database for real-time analytics. Billions of rows per second.",
        "logo_url": "https://cdn.jsdelivr.net/npm/simple-icons@latest/icons/clickhouse.svg",
    },
}


def _validate_host(host: str) -> tuple[bool, str]:
    """
    Block SSRF by rejecting private/loopback/link-local hosts.
    Returns (ok, error_message).
    """
    host = host.strip()
    if not host:
        return False, "Host cannot be empty."
    try:
        resolved = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
        for _, _, _, _, sockaddr in resolved:
            ip = ipaddress.ip_address(sockaddr[0])
            if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast:
                return False, f"Host '{host}' resolves to a private/internal address and cannot be used."
    except socket.gaierror:
        # Unresolvable hostname — block it. Internal Docker/Railway hostnames
        # that don't resolve from the public internet must not bypass SSRF checks.
        return False, f"Host '{host}' could not be resolved. Verify the hostname is correct."
    except Exception:
        pass
    return True, ""

router = APIRouter()
from app.core.templates import templates

_CLOUD_KEYS = frozenset({
    "supabase", "neon", "rds_postgres", "cloudsql_postgres",
    "planetscale", "rds_mysql", "cloudsql_mysql", "azure_sql",
    "clickhouse",
})


def _build_db_type_groups():
    """Return (core_types, cloud_types) dicts for the add/edit connection form."""
    drivers = get_all_drivers()
    core, cloud = {}, {}
    for key, driver in drivers.items():
        if not driver.supports_api:
            continue
        cfg = driver.to_config_dict()
        cfg["key"] = key
        (cloud if key in _CLOUD_KEYS else core)[key] = cfg
    return core, cloud


@router.get("/", response_class=HTMLResponse)
@router.get("", response_class=HTMLResponse)
async def list_connections(request: Request):
    """Display list of all database connections"""
    try:
        user = require_auth(request)

        # Get all user connections
        connections = ConnectionService.get_user_connections(user["id"])

        # ── Demo DB fallback ─────────────────────────────────────────────────
        # If the user has no connections and demo is configured, create it now.
        # Handles: existing users, signup race conditions, missed auto-connects.
        if not connections and settings.demo_db_host:
            try:
                ConnectionService.create_connection(
                    user_id=user["id"],
                    connection_name="Demo Database",
                    host=settings.demo_db_host,
                    port=settings.demo_db_port,
                    username=settings.demo_db_user,
                    password=settings.demo_db_password,
                    default_database=settings.demo_db_name,
                    db_type="postgresql",
                    skip_test=True,
                    is_demo=True,
                )
                connections = ConnectionService.get_user_connections(user["id"])
            except Exception as e:
                print(f"[Demo DB] Fallback create failed for user {user['id']}: {e}")

        # Build database catalog for "Add New" tab (RDBMS only — NoSQL hidden)
        drivers = get_all_drivers()
        sql_databases = {}
        for key, driver in drivers.items():
            if not driver.supports_api:
                continue
            config = driver.to_config_dict()
            config["key"] = key
            config["tagline"] = DB_INFO.get(key, {}).get("tagline", "")
            config["description"] = DB_INFO.get(key, {}).get("description", "")
            config["logo_url"] = DB_INFO.get(key, {}).get("logo_url", "")
            sql_databases[key] = config

        return templates.TemplateResponse(
            "connections/list.html",
            {
                "request": request,
                "user": user,
                "connections": connections,
                "sql_databases": sql_databases,
            }
        )

    except HTTPException:
        # Actual auth failure — legit reason to bounce to login
        return RedirectResponse(url="/auth/login", status_code=302)
    except Exception:
        # Anything else is a bug; log the traceback and re-raise so the
        # FastAPI 500 handler shows the operator + Sentry captures it.
        # Silent redirect-to-login here previously masked real errors and
        # made "clicking Databases does nothing" impossible to diagnose.
        import traceback
        traceback.print_exc()
        raise


@router.get("/add", response_class=HTMLResponse)
async def add_connection_page(request: Request):
    """Display add connection form"""
    try:
        user = require_auth(request)

        core_types, cloud_types = _build_db_type_groups()
        return templates.TemplateResponse(
            "connections/add.html",
            {
                "request": request,
                "user": user,
                "db_types": {**core_types, **cloud_types},
                "core_db_types": core_types,
                "cloud_db_types": cloud_types,
            }
        )

    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    except Exception:
        import traceback
        traceback.print_exc()
        raise


@router.post("/add")
async def add_connection(
    request: Request,
    connection_name: str = Form(...),
    db_type: str = Form(...),
    host: str = Form(...),
    port: int = Form(...),
    username: str = Form(...),
    password: str = Form(...),
    default_database: str = Form(...)
):
    """Handle add connection form submission"""
    try:
        user = require_auth(request)

        # ── SSRF check ──────────────────────────────────────────────────────
        host_ok, host_err = _validate_host(host)
        if not host_ok:
            core_types, cloud_types = _build_db_type_groups()
            return templates.TemplateResponse(
                "connections/add.html",
                {"request": request, "user": user,
                 "db_types": {**core_types, **cloud_types},
                 "core_db_types": core_types, "cloud_db_types": cloud_types,
                 "error": host_err, "connection_name": connection_name,
                 "db_type": db_type, "host": host, "port": port,
                 "username": username, "default_database": default_database},
                status_code=400,
            )

        # Create connection (return value intentionally unused — we redirect
        # to the connections list after creation; the row is fetched fresh there.)
        ConnectionService.create_connection(
            user_id=user["id"],
            connection_name=connection_name,
            host=host,
            port=port,
            username=username,
            password=password,
            default_database=default_database,
            db_type=db_type
        )
        
        # Redirect to connections list with success message
        return RedirectResponse(
            url=f"/connections?success=Connection '{connection_name}' added successfully",
            status_code=302
        )
    
    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    
    except ValueError as e:
        # Validation error — re-render the form with the error highlighted.
        # If the re-render itself blows up, raise so the real bug surfaces
        # instead of silently redirecting authed users back to /dashboard.
        try:
            user = require_auth(request)
            db_types = ConnectionService.get_supported_databases()
            return templates.TemplateResponse(
                "connections/add.html",
                {
                    "request": request,
                    "user": user,
                    "db_types": db_types,
                    "error": str(e),
                    "connection_name": connection_name,
                    "db_type": db_type,
                    "host": host,
                    "port": port,
                    "username": username,
                    "default_database": default_database
                },
                status_code=400
            )
        except HTTPException:
            return RedirectResponse(url="/auth/login", status_code=302)
        except Exception:
            import traceback
            traceback.print_exc()
            raise

    except Exception:
        # Real bug (not validation, not auth). Log + raise so the FastAPI
        # 500 handler + Sentry capture the traceback instead of masking it
        # as a login redirect.
        import traceback
        traceback.print_exc()
        raise


# ─── Tile-modal connection create ────────────────────────────────────────
# This is the endpoint the "Add New" tab's tile catalog posts to. Lives
# alongside /connections/add (the standalone form page) because both
# routes create the same resource — they just differ in UX entry point.
@router.post("/connect")
async def create_connection_from_tile(
    request: Request,
    connection_name: str = Form(...),
    db_type: str = Form(...),
    host: str = Form(...),
    port: int = Form(...),
    username: str = Form(...),
    password: str = Form(...),
    default_database: str = Form(...),
):
    """Create a connection from the DB-tile modal on /connections."""
    try:
        user = require_auth(request)

        ConnectionService.create_connection(
            user_id=user["id"],
            connection_name=connection_name,
            host=host,
            port=port,
            username=username,
            password=password,
            default_database=default_database,
            db_type=db_type,
        )

        return RedirectResponse(
            url=f"/connections/?success=Connection '{connection_name}' created successfully",
            status_code=302,
        )

    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    except ValueError as e:
        return RedirectResponse(
            url=f"/connections/?error={str(e)}",
            status_code=302,
        )
    except Exception:
        import traceback
        traceback.print_exc()
        raise


@router.get("/{connection_id}/edit", response_class=HTMLResponse)
async def edit_connection_page(request: Request, connection_id: int):
    """Display edit connection form"""
    try:
        user = require_auth(request)
        
        # Get connection details
        connection = ConnectionService.get_connection_by_id(connection_id, user["id"])

        if not connection:
            return RedirectResponse(
                url="/connections?error=Connection not found",
                status_code=302
            )

        # Demo DB is operator-managed — bounce direct URL access back to
        # the list. UI hides the link but a bookmarked URL would still hit
        # this route otherwise.
        if connection.get("is_demo"):
            return RedirectResponse(
                url="/connections?info=The Demo Database is managed by OrbixAPI and cannot be edited.",
                status_code=302,
            )

        return templates.TemplateResponse(
            "connections/edit.html",
            {
                "request": request,
                "user": user,
                "connection": connection
            }
        )
    
    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    except Exception:
        import traceback
        traceback.print_exc()
        raise


@router.post("/{connection_id}/edit")
async def edit_connection(
    request: Request,
    connection_id: int,
    connection_name: str = Form(...),
    host: str = Form(...),
    port: int = Form(...),
    username: str = Form(...),
    password: Optional[str] = Form(None),
    default_database: str = Form(...)
):
    """Handle edit connection form submission"""
    try:
        user = require_auth(request)

        # ── SSRF check ──────────────────────────────────────────────────────
        host_ok, host_err = _validate_host(host)
        if not host_ok:
            connection = ConnectionService.get_connection_by_id(connection_id, user["id"])
            return templates.TemplateResponse(
                "connections/edit.html",
                {"request": request, "user": user, "connection": connection, "error": host_err},
                status_code=400,
            )

        # Update connection (password is optional)
        ConnectionService.update_connection(
            connection_id=connection_id,
            user_id=user["id"],
            connection_name=connection_name,
            host=host,
            port=port,
            username=username,
            password=password if password else None,
            default_database=default_database
        )
        
        return RedirectResponse(
            url=f"/connections?success=Connection '{connection_name}' updated successfully",
            status_code=302
        )
    
    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    
    except ValueError as e:
        try:
            user = require_auth(request)
            connection = ConnectionService.get_connection_by_id(connection_id, user["id"])
            return templates.TemplateResponse(
                "connections/edit.html",
                {
                    "request": request,
                    "user": user,
                    "connection": connection,
                    "error": str(e)
                },
                status_code=400
            )
        except HTTPException:
            return RedirectResponse(url="/auth/login", status_code=302)
        except Exception:
            import traceback
            traceback.print_exc()
            raise

    except Exception:
        import traceback
        traceback.print_exc()
        raise


@router.post("/{connection_id}/delete")
async def delete_connection(request: Request, connection_id: int):
    """Handle delete connection"""
    try:
        user = require_auth(request)
        
        # Get connection name before deleting
        connection = ConnectionService.get_connection_by_id(connection_id, user["id"])
        if not connection:
            return RedirectResponse(
                url="/connections?error=Connection not found",
                status_code=302
            )
        
        connection_name = connection["connection_name"]
        
        # Delete connection
        success = ConnectionService.delete_connection(connection_id, user["id"])
        
        if success:
            return RedirectResponse(
                url=f"/connections?success=Connection '{connection_name}' deleted successfully",
                status_code=302
            )
        else:
            return RedirectResponse(
                url="/connections?error=Failed to delete connection",
                status_code=302
            )
    
    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    except Exception as e:
        print(f"❌ Error in delete_connection: {type(e).__name__}: {e}")
        return RedirectResponse(url="/connections?error=Failed+to+delete+connection", status_code=302)


@router.post("/{connection_id}/test")
async def test_connection(request: Request, connection_id: int):
    """Test connection health (AJAX endpoint)"""
    try:
        user = require_auth(request)
        
        success, message = ConnectionService.test_connection_health(connection_id, user["id"])
        
        return JSONResponse({
            "success": success,
            "message": message
        })
    
    except HTTPException:
        return JSONResponse({
            "success": False,
            "message": "Authentication required"
        }, status_code=401)
    except Exception as e:
        print(f"❌ Error in test_connection: {type(e).__name__}: {e}")
        return JSONResponse({"success": False, "message": "Connection test failed. Check server logs."}, status_code=500)


@router.get("/{connection_id}/tables")
async def get_connection_tables(request: Request, connection_id: int):
    """Get schemas and tables for a connection (AJAX endpoint)"""
    try:
        user = require_auth(request)
        
        # Get schemas
        schemas = ConnectionService.get_connection_schemas(connection_id, user["id"])
        
        # Build flat list of tables with schema included
        tables_list = []
        for schema in schemas:
            tables = ConnectionService.get_schema_tables(connection_id, user["id"], schema)
            for table in tables:
                tables_list.append({
                    "schema": schema,
                    "table_name": table["table_name"],
                    "row_count": table.get("row_count"),
                    "object_type": table.get("object_type", "table")
                })
        
        return JSONResponse({
            "success": True,
            "tables": tables_list
        })
    
    except HTTPException:
        return JSONResponse({
            "success": False,
            "message": "Authentication required"
        }, status_code=401)
    except Exception as e:
        print(f"❌ Error in get_connection_tables: {type(e).__name__}: {e}")
        return JSONResponse({"success": False, "message": "Failed to fetch tables. Check server logs."}, status_code=500)


@router.post("/test-before-save")
async def test_before_save(
    request: Request,
    db_type: str = Form("postgresql"),
    host: str = Form(...),
    port: int = Form(...),
    username: str = Form(...),
    password: str = Form(...),
    default_database: str = Form(...)
):
    """Test connection before saving (used in add/edit forms)"""
    try:
        require_auth(request)

        host_ok, host_err = _validate_host(host)
        if not host_ok:
            return JSONResponse({"success": False, "message": host_err}, status_code=400)

        success, message = ConnectionService.test_connection_by_type(
            db_type, host, port, default_database, username, password
        )
        
        return JSONResponse({
            "success": success,
            "message": message
        })
    
    except Exception as e:
        print(f"❌ Error in test_before_save: {type(e).__name__}: {e}")
        return JSONResponse({"success": False, "message": "Connection test failed. Check server logs."}, status_code=500)