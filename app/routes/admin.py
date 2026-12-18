# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Admin Routes
Admin-only dashboard. Returns 404 to non-admins so the route is not advertised.
"""

from fastapi import APIRouter, Request, Depends
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import text

from app.core.log_filters import sql_error, sql_refused_write
from app.core.engine import get_platform_engine
from app.middleware.session import require_admin

router = APIRouter()
from app.core.templates import templates


def _safe_scalar(conn, query, params=None, default=0):
    """Execute a scalar query, returning default on any error (missing table, etc.)."""
    try:
        return conn.execute(text(query), params or {}).scalar() or default
    except Exception:
        return default


def _safe_fetchall(conn, query, params=None):
    """Execute a fetchall query, returning empty list on any error."""
    try:
        return conn.execute(text(query), params or {}).fetchall()
    except Exception:
        return []


def _get_admin_stats() -> dict:
    """Fetch platform-wide statistics for the admin dashboard."""
    engine = get_platform_engine()

    with engine.connect() as conn:
        # ── Users ────────────────────────────────────────────────
        total_users = _safe_scalar(conn, "SELECT COUNT(*) FROM users WHERE deleted_at IS NULL")

        active_users_7d = _safe_scalar(conn, """
            SELECT COUNT(DISTINCT user_id) FROM user_sessions
            WHERE last_activity > NOW() - INTERVAL '7 days'
        """)

        new_users_30d = _safe_scalar(conn, """
            SELECT COUNT(*) FROM users
            WHERE created_at > NOW() - INTERVAL '30 days'
        """)

        # ── APIs ─────────────────────────────────────────────────
        total_apis = _safe_scalar(conn, "SELECT COUNT(*) FROM generated_apis")
        active_apis = _safe_scalar(conn,
            "SELECT COUNT(*) FROM generated_apis WHERE is_active = true")

        # ── Connections ──────────────────────────────────────────
        total_connections = _safe_scalar(conn,
            "SELECT COUNT(*) FROM user_database_connections WHERE is_active = true")

        # ── Request volume ───────────────────────────────────────
        requests_today = _safe_scalar(conn,
            "SELECT COUNT(*) FROM api_logs WHERE timestamp >= CURRENT_DATE")

        requests_7d = _safe_scalar(conn,
            "SELECT COUNT(*) FROM api_logs WHERE timestamp >= NOW() - INTERVAL '7 days'")

        # Error rate last 24 h
        total_24h  = _safe_scalar(conn,
            "SELECT COUNT(*) FROM api_logs WHERE timestamp >= NOW() - INTERVAL '24 hours'")
        errors_24h = _safe_scalar(conn, f"""
            SELECT COUNT(*) FROM api_logs
            WHERE timestamp >= NOW() - INTERVAL '24 hours' AND {sql_error()}
        """)
        refused_24h = _safe_scalar(conn, f"""
            SELECT COUNT(*) FROM api_logs
            WHERE timestamp >= NOW() - INTERVAL '24 hours' AND {sql_refused_write()}
        """)
        error_rate = round((errors_24h / total_24h * 100) if total_24h > 0 else 0, 1)

        # Avg response time — COALESCE avoids NULL from AVG on empty set
        avg_response_ms = _safe_scalar(conn, """
            SELECT COALESCE(ROUND(AVG(response_time_ms)), 0)
            FROM api_logs
            WHERE timestamp >= NOW() - INTERVAL '24 hours'
              AND response_time_ms IS NOT NULL
        """)

        # ── Scheduler ────────────────────────────────────────────
        active_schedules = _safe_scalar(conn,
            "SELECT COUNT(*) FROM scheduled_jobs WHERE is_active = true")

        # ── Recent users ─────────────────────────────────────────
        recent_users_rows = _safe_fetchall(conn, """
            SELECT u.id, u.username, u.email, u.is_active, u.email_verified,
                   u.created_at,
                   COUNT(DISTINCT g.id)  AS api_count,
                   COUNT(DISTINCT c.id)  AS conn_count,
                   u.is_admin
            FROM users u
            LEFT JOIN generated_apis g ON g.user_id = u.id
            LEFT JOIN user_database_connections c
                   ON c.user_id = u.id AND c.is_active = true
            WHERE u.deleted_at IS NULL
            GROUP BY u.id, u.username, u.email, u.is_active, u.email_verified, u.created_at, u.is_admin
            ORDER BY u.created_at DESC
            LIMIT 20
        """)

        recent_users = [
            {
                "id": r[0],
                "username": r[1],
                "email": r[2],
                "is_active": r[3],
                "email_verified": r[4],
                "created_at": r[5].strftime("%b %d, %Y") if r[5] else "—",
                "api_count": r[6],
                "conn_count": r[7],
                "is_admin": r[8],
            }
            for r in recent_users_rows
        ]

        # ── Top endpoints by request volume ──────────────────────
        top_endpoints_rows = _safe_fetchall(conn, """
            SELECT path AS endpoint, COUNT(*) AS hits,
                   COALESCE(ROUND(AVG(response_time_ms)), 0) AS avg_ms
            FROM api_logs
            WHERE timestamp >= NOW() - INTERVAL '7 days'
            GROUP BY path
            ORDER BY hits DESC
            LIMIT 10
        """)

        top_endpoints = [
            {"endpoint": r[0], "hits": r[1], "avg_ms": r[2] or 0}
            for r in top_endpoints_rows
        ]


    return {
        "total_users": total_users,
        "active_users_7d": active_users_7d,
        "new_users_30d": new_users_30d,
        "total_apis": total_apis,
        "active_apis": active_apis,
        "total_connections": total_connections,
        "requests_today": requests_today,
        "requests_7d": requests_7d,
        "error_rate": error_rate,
        "writes_refused_24h": refused_24h,
        "avg_response_ms": avg_response_ms,
        "active_schedules": active_schedules,
        "recent_users": recent_users,
        "top_endpoints": top_endpoints,
    }


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def admin_dashboard(request: Request, user=Depends(require_admin)):
    """Admin dashboard — platform overview."""
    error_msg = None
    try:
        stats = _get_admin_stats()
    except Exception as exc:
        # DB blip / missing migration — show a degraded dashboard, never crash.
        import logging
        logging.getLogger(__name__).error(f"[admin] _get_admin_stats failed: {exc}", exc_info=True)
        stats = {
            "total_users": 0, "active_users_7d": 0, "new_users_30d": 0,
            "total_apis": 0, "active_apis": 0, "total_connections": 0,
            "requests_today": 0, "requests_7d": 0, "error_rate": 0,
            "writes_refused_24h": 0,
            "avg_response_ms": 0, "active_schedules": 0,
            "recent_users": [], "top_endpoints": [],
        }
        error_msg = "Dashboard stats temporarily unavailable — DB query failed. Check server logs."

    return templates.TemplateResponse(
        "admin/index.html",
        {"request": request, "user": user, "stats": stats, "error_msg": error_msg},
    )


@router.post("/users/{user_id}/delete")
async def delete_user(user_id: int, request: Request, user=Depends(require_admin)):
    """
    Soft-delete a user (admin-only). Keeps the record (audit trail / api_logs) but
    revokes all access. Guards: cannot delete yourself or another admin.
    """
    from app.services.auth_service import AuthService

    if user_id == user["id"]:
        return RedirectResponse(url="/monitoring?error=You can't delete your own account.", status_code=302)

    engine = get_platform_engine()
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT username, is_admin FROM users WHERE id = :uid"),
            {"uid": user_id},
        ).fetchone()

    if not row:
        return RedirectResponse(url="/monitoring?error=User not found.", status_code=302)
    if row[1]:  # is_admin
        return RedirectResponse(url="/monitoring?error=Admin accounts can't be deleted here.", status_code=302)

    if AuthService.soft_delete_user(user_id):
        return RedirectResponse(
            url=f"/monitoring?success=User '{row[0]}' deleted — record kept, access revoked.",
            status_code=302,
        )
    return RedirectResponse(url="/monitoring?info=User already deleted.", status_code=302)


# ---------------------------------------------------------------------------
# GET /monitoring/rls-status — live RLS enforcement check (admin only)
# ---------------------------------------------------------------------------
# Returns JSON describing which DB role each engine connects as and runs a
# live probe (connect as the request engine without app.user_id, count rows
# from a protected table). If the probe returns rows, RLS is NOT enforcing.
# Use this to verify enforcement at any time, not just at startup.

@router.get("/rls-status")
async def rls_status(request: Request, user=Depends(require_admin)):
    """Live RLS enforcement diagnostic. Admin-only."""
    from app.core.engine import get_request_engine
    from sqlalchemy.exc import ProgrammingError

    out: dict = {
        "rls_active":     None,
        "platform_user":  None,
        "request_user":   None,
        "probe_result":   None,
        "probe_table":    "generated_apis",
        "probe_explain":  None,
    }
    try:
        pe = get_platform_engine()
        re = get_request_engine()
        out["platform_user"] = pe.url.username
        out["request_user"]  = re.url.username
        out["rls_active"]    = (pe.url.username != re.url.username)
    except Exception as exc:
        out["probe_explain"] = f"engine init failed: {type(exc).__name__}: {exc}"
        return JSONResponse(out, status_code=500)

    # Live probe: connect as request engine, no app.user_id set.
    # RLS-enforced: must return 0 rows (or possibly raise InsufficientPrivilege).
    # Bypass mode:  returns whatever rows exist (proves RLS is NOT enforcing).
    try:
        with re.connect() as conn:
            n = conn.execute(text("SELECT COUNT(*) FROM generated_apis")).scalar()
        out["probe_result"] = int(n) if n is not None else None
        if out["rls_active"] and n != 0:
            # Request engine is supposedly under no-bypass role, but we still
            # see rows without app.user_id — this would mean either the role
            # has BYPASSRLS, or no policies are attached to generated_apis.
            out["probe_explain"] = (
                "FAIL: rls_active=true but probe sees rows. Check that "
                "orbix_app has rolbypassrls=false and policies are attached."
            )
        elif out["rls_active"] and n == 0:
            out["probe_explain"] = "OK: request engine sees 0 rows without app.user_id (RLS enforcing)"
        elif not out["rls_active"]:
            out["probe_explain"] = (
                "BYPASS MODE: request engine = platform engine (RLS not enforcing). "
                "Set PLATFORM_DB_APP_USER + PLATFORM_DB_APP_PASSWORD to activate."
            )
    except ProgrammingError as exc:
        # Could be "permission denied" — also a valid signal RLS is working
        out["probe_explain"] = f"ProgrammingError: {exc}"

    return JSONResponse(out)


# ---------------------------------------------------------------------------
# GET /monitoring/redis-status — snapshot-cache connectivity check (admin)
# ---------------------------------------------------------------------------
# Returns JSON describing whether Redis is reachable, with credentials
# redacted out of the URL. Use this to verify Railway's Redis service is
# correctly attached to the app service in any environment.
#
# Response shape:
#   {
#     "configured":    bool   — REDIS_URL env var was set
#     "connected":     bool   — live PING succeeded just now
#     "url":           str    — scheme://host:port (no credentials)
#     "connected_at":  float  — monotonic ts of initial successful connect
#     "last_attempt":  float  — monotonic ts of most recent connect attempt
#     "last_error":    str    — connect/ping failure reason, if any
#     "reconnect_in":  int    — seconds until next reconnect attempt (0 if connected)
#   }

@router.get("/redis-status")
async def redis_status(request: Request, user=Depends(require_admin)):
    """Live Redis connectivity diagnostic. Admin-only."""
    from app.core.redis_client import get_status
    return JSONResponse(get_status())


