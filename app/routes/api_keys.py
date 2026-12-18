# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - API Key Management Routes
Generate, list, and revoke API keys
"""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from app.middleware.session import require_auth
from app.services.api_key_service import APIKeyService

router = APIRouter()
from app.core.templates import templates


@router.get("/", response_class=HTMLResponse)
async def api_keys_page(request: Request):
    """Display API keys management page"""
    try:
        user = require_auth(request)
        keys = APIKeyService.list_keys(user["id"])

        return templates.TemplateResponse(
            "api_keys/index.html",
            {"request": request, "user": user, "keys": keys},
        )

    except Exception:
        return RedirectResponse(url="/auth/login", status_code=302)


@router.post("/create")
async def create_key(request: Request):
    """Create a new API key (AJAX endpoint)"""
    try:
        user = require_auth(request)
    except Exception:
        return JSONResponse({"error": "Not authenticated"}, status_code=401)

    try:
        body = await request.json()
    except Exception:
        body = {}

    name = body.get("name", "Unnamed Key")
    expires_days = body.get("expires_days")  # None = never

    if expires_days:
        expires_days = int(expires_days)

    result = APIKeyService.create_key(user["id"], name, expires_days)

    return JSONResponse({
        "success": True,
        "raw_key": result["raw_key"],
        "key_prefix": result["key_prefix"],
        "name": result["name"],
        "id": result["id"],
    })


@router.post("/{key_id}/revoke")
async def revoke_key(request: Request, key_id: int):
    """Revoke an API key"""
    try:
        user = require_auth(request)
    except Exception:
        return RedirectResponse(url="/auth/login", status_code=302)

    APIKeyService.revoke_key(key_id, user["id"])
    return RedirectResponse(url="/api-keys", status_code=302)
