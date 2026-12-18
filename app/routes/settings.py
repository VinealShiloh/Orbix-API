# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Account Settings Routes
Self-service account management: change password and delete (soft-delete) account.
All POSTs are same-origin form submits, so they pass the CsrfMiddleware Origin/Referer check.
"""

from fastapi import APIRouter, Request, Form, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from datetime import datetime, timezone

from app.services.auth_service import AuthService
from app.services.email_service import send_password_changed_email
from app.middleware.session import require_auth, SESSION_COOKIE_NAME
from app.core.security import validate_password_strength

router = APIRouter()
from app.core.templates import templates


def _get_client_ip(request: Request) -> str:
    """Real client IP, honoring X-Forwarded-For (leftmost = original client)."""
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def settings_page(request: Request, user=Depends(require_auth)):
    """Account settings — profile info, change password, danger zone."""
    account = AuthService.get_user_by_id(user["id"])
    return templates.TemplateResponse(
        "settings/index.html",
        {
            "request": request,
            "user": user,
            "account": account,
            "success": request.query_params.get("success"),
            "error": request.query_params.get("error"),
        },
    )


@router.post("/password")
async def change_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    user=Depends(require_auth),
):
    """Change the logged-in user's password (verifies current password first)."""
    if new_password != confirm_password:
        return RedirectResponse(url="/settings?error=New passwords do not match.", status_code=302)

    is_valid, pw_error = validate_password_strength(new_password)
    if not is_valid:
        return RedirectResponse(url=f"/settings?error={pw_error}", status_code=302)

    ok, reason = AuthService.update_password(user["id"], current_password, new_password)
    if not ok:
        return RedirectResponse(url=f"/settings?error={reason}", status_code=302)

    # Fire-and-forget "your password changed" notification.
    info = AuthService.get_user_info_by_id(user["id"])
    if info:
        ip = _get_client_ip(request)
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        send_password_changed_email(info["email"], info["username"], ip, ts)

    # The change expired every session for this account, this browser's
    # included, so /settings would land on a dead cookie. Send the user to
    # login and clear the cookie the way logout does.
    response = RedirectResponse(
        url="/auth/login?password_changed=1",
        status_code=302,
    )
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return response


@router.post("/delete")
async def delete_account(
    request: Request,
    password: str = Form(...),
    user=Depends(require_auth),
):
    """
    Self-delete (soft-delete) the account. Requires the current password as
    confirmation. Keeps the record, revokes sessions + API keys, then clears the
    session cookie and sends the user to login.
    """
    if not AuthService.verify_password_for_user(user["id"], password):
        return RedirectResponse(
            url="/settings?error=Password is incorrect. Account was not deleted.",
            status_code=302,
        )

    AuthService.soft_delete_user(user["id"])

    response = RedirectResponse(url="/auth/login?deleted=1", status_code=302)
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return response
