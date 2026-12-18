# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Dashboard Routes
Dashboard and statistics endpoints
"""

import traceback

from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from app.middleware.session import require_auth
from app.core.log_filters import sql_refused_write
from app.core.engine import get_platform_engine

router = APIRouter()
from app.core.templates import templates


def _get_dashboard_stats(user_id: int) -> dict:
    """Fetch real dashboard statistics from the database"""
    engine = get_platform_engine()

    with engine.connect() as conn:
        # Total active connections
        total_connections = conn.execute(
            text("""
                SELECT COUNT(*) FROM user_database_connections
                WHERE user_id = :uid AND is_active = true
            """),
            {"uid": user_id}
        ).scalar() or 0

        # Total generated APIs (active + inactive)
        total_apis = conn.execute(
            text("SELECT COUNT(*) FROM generated_apis WHERE user_id = :uid"),
            {"uid": user_id}
        ).scalar() or 0

        # Active APIs only
        active_apis = conn.execute(
            text("""
                SELECT COUNT(*) FROM generated_apis
                WHERE user_id = :uid AND is_active = true
            """),
            {"uid": user_id}
        ).scalar() or 0

        # Requests today (from api_logs, may be 0 until logging is wired),
        # with refused writes counted separately — they are the product working.
        row_today = conn.execute(
            text(f"""
                SELECT COUNT(*),
                       COUNT(*) FILTER (WHERE {sql_refused_write()})
                FROM api_logs
                WHERE user_id = :uid
                AND timestamp >= CURRENT_DATE
            """),
            {"uid": user_id}
        ).fetchone()
        total_requests_today = (row_today[0] if row_today else 0) or 0
        writes_refused_today = (row_today[1] if row_today else 0) or 0

        # Recent APIs (last 5 active)
        recent_rows = conn.execute(
            text("""
                SELECT
                    ga.id, ga.api_name, ga.base_path,
                    ga.enabled_methods, ga.is_active, ga.created_at,
                    udc.connection_name, udc.db_type,
                    ga.schema_name, ga.table_name
                FROM generated_apis ga
                JOIN user_database_connections udc ON ga.connection_id = udc.id
                WHERE ga.user_id = :uid
                ORDER BY ga.created_at DESC
                LIMIT 5
            """),
            {"uid": user_id}
        ).fetchall()

        recent_apis = [
            {
                "id": row[0],
                "api_name": row[1],
                "base_path": row[2],
                "enabled_methods": row[3],
                "is_active": row[4],
                "created_at": row[5],
                "connection_name": row[6],
                "db_type": row[7],
                "schema_name": row[8],
                "table_name": row[9],
            }
            for row in recent_rows
        ]

    return {
        "total_connections": total_connections,
        "total_apis": total_apis,
        "active_apis": active_apis,
        "total_requests_today": total_requests_today,
        "writes_refused_today": writes_refused_today,
        "recent_apis": recent_apis,
    }


@router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    """Display main dashboard"""
    # Auth check — redirect to login if unauthenticated
    try:
        user = require_auth(request)
    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)

    # Stats fetch — log errors but don't hide them behind a login redirect
    try:
        stats = _get_dashboard_stats(user["id"])
    except Exception as exc:
        print(f"[Dashboard] Error fetching stats for user {user['id']}: {exc}")
        traceback.print_exc()
        stats = {
            "total_connections": 0,
            "total_apis": 0,
            "active_apis": 0,
            "total_requests_today": 0,
            "writes_refused_today": 0,
            "recent_apis": [],
        }

    return templates.TemplateResponse(
        "dashboard/index.html",
        {
            "request": request,
            "user": user,
            "stats": stats
        }
    )