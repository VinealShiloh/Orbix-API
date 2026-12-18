# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — Analytics Routes
Per-user API usage stats pulled from api_logs (partitioned by timestamp).
"""

from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from app.core.log_filters import sql_error, sql_refused_write
from app.core.engine import user_scoped_transaction
from app.middleware.session import require_auth


router = APIRouter()
from app.core.templates import templates



def _rates(total: int, refused: int, errors: int) -> tuple[float, float]:
    """
    (error_rate, success_rate) over real traffic, as percentages.

    Refused writes are excluded from the denominator as well as the
    numerator: the transport layer turning away a POST is neither a request
    Orbix served nor one it failed, and counting it either way moves the
    number the operator is actually watching. A user whose only traffic was
    refused writes divides by zero, which is why the guard is here and not
    an assumption.
    """
    served = total - refused
    if served <= 0:
        return 0.0, 0.0
    error_pct = round(errors / served * 100, 1)
    return error_pct, round(100.0 - error_pct, 1)


def _get_kpi_stats(user_id: int) -> dict:
    """30-day KPI summary for the analytics page header cards."""
    try:
        with user_scoped_transaction(user_id) as conn:
            row = conn.execute(
                text(f"""
                    SELECT
                        COUNT(*)                                            AS total_requests,
                        COUNT(*) FILTER (WHERE method = 'GET'
                                         AND status_code < 400)             AS reads_served,
                        COUNT(*) FILTER (WHERE {sql_error()})  AS total_errors,
                        COUNT(*) FILTER (WHERE {sql_refused_write()})  AS writes_refused,
                        ROUND(AVG(response_time_ms))::int                  AS avg_response_ms,
                        percentile_cont(0.95) WITHIN GROUP (
                            ORDER BY response_time_ms)::int                 AS p95_ms,
                        COALESCE(SUM(response_size_bytes), 0)::bigint       AS bytes_served
                    FROM api_logs
                    WHERE user_id   = :user_id
                    AND   timestamp >= NOW() - INTERVAL '30 days'
                """),
                {"user_id": user_id},
            ).fetchone()

            total     = row[0] or 0
            reads     = row[1] or 0
            errors    = row[2] or 0
            refused   = row[3] or 0
            avg_ms    = row[4] or 0
            p95_ms    = row[5] or 0
            byte_sum  = row[6] or 0

            error_pct, ok_pct = _rates(total, refused, errors)

            if byte_sum >= 1_073_741_824:
                bytes_human, bytes_unit = f"{byte_sum / 1_073_741_824:.1f}", "GB"
            elif byte_sum >= 1_048_576:
                bytes_human, bytes_unit = f"{byte_sum / 1_048_576:.1f}", "MB"
            elif byte_sum >= 1024:
                bytes_human, bytes_unit = f"{byte_sum / 1024:.0f}", "kB"
            else:
                bytes_human, bytes_unit = str(byte_sum), "B"

            return {
                "total_requests":  total,
                "reads_served":    reads,
                "bytes_human":     bytes_human,
                "bytes_unit":      bytes_unit,
                "total_errors":    errors,
                "writes_refused":  refused,
                "error_rate":      error_pct,
                "success_rate":    ok_pct,
                "avg_response_ms": avg_ms,
                "p95_ms":          p95_ms,
                "bytes_served":    byte_sum,
            }
    except Exception as e:
        print(f"⚠️  _get_kpi_stats failed: {e}")
        return {
            "total_requests": 0, "reads_served": 0, "total_errors": 0,
            "writes_refused": 0, "error_rate": 0.0, "success_rate": 0.0,
            "avg_response_ms": 0, "p95_ms": 0, "bytes_served": 0,
            "bytes_human": "0", "bytes_unit": "B",
        }


def _get_top_endpoints(user_id: int) -> list:
    """Top 10 endpoints by request volume over the last 30 days."""
    try:
        with user_scoped_transaction(user_id) as conn:
            rows = conn.execute(
                text(f"""
                    SELECT
                        al.api_id,
                        ga.api_name,
                        ga.base_path,
                        udc.connection_name,
                        COUNT(*)                                            AS requests,
                        COUNT(*) FILTER (WHERE {sql_error('al')})  AS errors,
                        COUNT(*) FILTER (WHERE {sql_refused_write('al')})  AS writes_refused,
                        ROUND(AVG(al.response_time_ms))::int               AS avg_ms,
                        percentile_cont(0.95) WITHIN GROUP (
                            ORDER BY al.response_time_ms)::int              AS p95_ms,
                        MAX(al.timestamp)                                   AS last_called
                    FROM api_logs al
                    JOIN generated_apis ga ON ga.id = al.api_id
                    LEFT JOIN user_database_connections udc
                           ON udc.id = ga.connection_id
                    WHERE al.user_id   = :user_id
                    AND   al.timestamp >= NOW() - INTERVAL '30 days'
                    GROUP BY al.api_id, ga.api_name, ga.base_path, udc.connection_name
                    ORDER BY requests DESC
                    LIMIT 10
                """),
                {"user_id": user_id},
            ).fetchall()

            return [
                {
                    "api_id":      r[0],
                    "api_name":    r[1],
                    "base_path":   r[2],
                    "database":    r[3] or "—",
                    "requests":       r[4],
                    "errors":         r[5],
                    "writes_refused": r[6],
                    "avg_ms":         r[7] or 0,
                    "p95_ms":         r[8] or 0,
                    "last_called":    r[9],
                    "error_rate":     round((r[5] / r[4] * 100), 1) if r[4] else 0.0,
                }
                for r in rows
            ]
    except Exception as e:
        print(f"⚠️  _get_top_endpoints failed: {e}")
        return []


def _get_key_usage(user_id: int) -> list:
    """
    Every key the user holds, with what it actually did in the window.

    Counted from api_logs rather than api_keys.usage_count, so the figure is
    the same traffic the rest of this page reports and is bounded by the same
    30 days. LEFT JOIN on purpose: a key with no reads is the one worth
    seeing, because an unused key is one that can be revoked.
    """
    try:
        with user_scoped_transaction(user_id) as conn:
            rows = conn.execute(
                text("""
                    SELECT
                        ak.name,
                        ak.key_prefix,
                        ak.is_active,
                        COUNT(al.id)                AS reads,
                        MAX(al.timestamp)           AS last_call
                    FROM api_keys ak
                    LEFT JOIN api_logs al
                           ON al.api_key_id = ak.id
                          AND al.timestamp  >= NOW() - INTERVAL '30 days'
                    WHERE ak.user_id = :user_id
                    GROUP BY ak.id, ak.name, ak.key_prefix, ak.is_active
                    ORDER BY reads DESC, ak.name
                    LIMIT 6
                """),
                {"user_id": user_id},
            ).fetchall()

            return [
                {
                    "name":      r[0],
                    "prefix":    r[1],
                    "is_active": r[2],
                    "reads":     r[3] or 0,
                    "last_call": r[4],
                }
                for r in rows
            ]
    except Exception as e:
        print(f"⚠️  _get_key_usage failed: {e}")
        return []


def _get_refused_verbs(user_id: int) -> list:
    """
    Which verbs were refused, widest bar first.

    Rendered server-side: it is four rows that never change between page
    loads, so shipping JavaScript to fetch and build them would be work the
    template already does for free.
    """
    try:
        with user_scoped_transaction(user_id) as conn:
            rows = conn.execute(
                text(f"""
                    SELECT method, COUNT(*) AS n
                    FROM api_logs
                    WHERE user_id   = :user_id
                    AND   timestamp >= NOW() - INTERVAL '30 days'
                    AND   {sql_refused_write()}
                    GROUP BY method
                    ORDER BY n DESC
                """),
                {"user_id": user_id},
            ).fetchall()

            if not rows:
                return []
            widest = rows[0][1] or 1
            return [
                {"verb": r[0], "count": r[1], "pct": round(r[1] / widest * 100)}
                for r in rows
            ]
    except Exception as e:
        print(f"⚠️  _get_refused_verbs failed: {e}")
        return []


@router.get("/", response_class=HTMLResponse)
async def analytics_page(request: Request):
    """Analytics dashboard — KPI cards + top endpoints table."""
    try:
        user = require_auth(request)
        kpi           = _get_kpi_stats(user["id"])
        top_endpoints = _get_top_endpoints(user["id"])
        key_usage     = _get_key_usage(user["id"])
        refused_verbs = _get_refused_verbs(user["id"])

        return templates.TemplateResponse(
            "analytics/index.html",
            {
                "request":        request,
                "user":           user,
                "kpi":            kpi,
                "top_endpoints":  top_endpoints,
                "key_usage":      key_usage,
                "refused_verbs":  refused_verbs,
            },
        )
    except HTTPException:
        from fastapi.responses import RedirectResponse
        return RedirectResponse(url="/auth/login", status_code=302)
    except Exception as e:
        print(f"❌ Error in analytics_page: {e}")
        from fastapi.responses import RedirectResponse
        return RedirectResponse(url="/dashboard", status_code=302)


@router.get("/chart-data")
async def analytics_chart_data(request: Request):
    """
    JSON endpoint for Chart.js — returns 30-day daily request + error counts.
    Response shape:
      { "labels": ["Apr 01", ...], "requests": [...], "errors": [...],
        "writes_refused": [...] }

    "errors" excludes writes the transport layer refused; those are reported
    separately as "writes_refused". Additive change — existing keys are intact.
    """
    try:
        user = require_auth(request)

        with user_scoped_transaction(user["id"]) as conn:
            rows = conn.execute(
                text(f"""
                    SELECT
                        DATE_TRUNC('day', timestamp)                        AS day,
                        COUNT(*)                                            AS requests,
                        COUNT(*) FILTER (WHERE {sql_error()})  AS errors,
                        COUNT(*) FILTER (WHERE {sql_refused_write()})  AS writes_refused
                    FROM api_logs
                    WHERE user_id   = :user_id
                    AND   timestamp >= NOW() - INTERVAL '30 days'
                    GROUP BY 1
                    ORDER BY 1
                """),
                {"user_id": user["id"]},
            ).fetchall()

        labels   = []
        requests = []
        errors   = []
        refused  = []
        for row in rows:
            labels.append(row[0].strftime("%b %d") if row[0] else "")
            requests.append(int(row[1]))
            errors.append(int(row[2]))
            refused.append(int(row[3]))

        return JSONResponse({"labels": labels, "requests": requests,
                             "errors": errors, "writes_refused": refused})

    except HTTPException:
        return JSONResponse({"error": "Authentication required"}, status_code=401)
    except Exception as e:
        print(f"❌ Error in analytics_chart_data: {e}")
        return JSONResponse({"labels": [], "requests": [], "errors": [],
                             "writes_refused": []})
