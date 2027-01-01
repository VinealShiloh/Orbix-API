# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Agent keys page — a signed-in person creates and revokes keys here."""
import re
from typing import List

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.templates import templates
from app.middleware.session import require_auth
from app.services import ready_agent
from app.services.agent_service import EXPIRY_CHOICES, AgentService
from app.services.agent_tools import MAX_ROWS
from app.services.connection_service import ConnectionService

router = APIRouter()


def _page(request: Request, user: dict, status_code: int = 200, **extra):
    connections = ConnectionService.get_user_connections(user["id"])
    activity = AgentService.recent_activity(user["id"])
    names = {str(c["id"]): c["connection_name"] for c in connections}
    for a in activity:      # the log stores ids; a person knows databases by name
        a["target"] = re.sub(r"^source (\d+)", lambda m: names.get(m[1], m[0]), a["target"] or "")
    return templates.TemplateResponse(
        request, "agents/index.html",
        {
            "request": request, "user": user,
            "keys": AgentService.list_keys(user["id"]),
            "activity": activity,
            "connections": connections,
            "expiry_choices": EXPIRY_CHOICES, "max_rows": MAX_ROWS,
            "apps": ready_agent.APPS,
            **extra,
        },
        status_code=status_code,
        headers={"Cache-Control": "no-store"},   # the page may be showing a key
    )


@router.get("", response_class=HTMLResponse)
def agents_page(request: Request, database: str = ""):
    try:
        user = require_auth(request)
    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    return _page(request, user, chosen=database)


@router.post("/create", response_class=HTMLResponse)
def create_agent_key(
    request: Request,
    name: str = Form(""),
    connection_ids: List[int] = Form(default=[]),
    expires_days: int = Form(30),
):
    try:
        user = require_auth(request)
    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    try:
        raw_key = AgentService.create_key(user["id"], name, connection_ids, expires_days)
    except ValueError as e:
        return _page(request, user, 400, error=str(e))
    return _page(request, user, raw_key=raw_key)


@router.post("/ready-made", response_class=HTMLResponse)
def create_ready_made_agent(
    request: Request,
    name: str = Form(""),
    connection_id: int = Form(0),
    expires_days: int = Form(30),
    app: str = Form("claude"),
):
    try:
        user = require_auth(request)
    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    mcp_url = f"{request.url.scheme}://{request.url.netloc}/mcp"
    try:
        agent = ready_agent.create(user["id"], name, connection_id, expires_days, mcp_url, app)
    except ValueError as e:
        return _page(request, user, 400, ready_error=str(e), chosen=str(connection_id), chosen_app=app)
    return _page(request, user, ready=agent)


@router.post("/{key_id}/revoke")
def revoke_agent_key(request: Request, key_id: int):
    try:
        user = require_auth(request)
    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    AgentService.revoke_key(key_id, user["id"])
    return RedirectResponse(url="/agents", status_code=302)
