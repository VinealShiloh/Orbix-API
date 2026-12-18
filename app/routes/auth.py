# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Authentication Routes
Login, signup, logout, password reset endpoints
"""

from fastapi import APIRouter, Request, Form
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from typing import Optional
from app.services.auth_service import AuthService
from app.services.connection_service import ConnectionService
from app.services.email_service import (
    send_password_reset_email,
    send_verification_email,
    send_login_notification_email,
    send_welcome_email,
    send_password_changed_email,
    send_signup_attempted_email,
)
from datetime import datetime, timezone
from app.middleware.session import get_current_user, SESSION_COOKIE_NAME
from app.core.security import validate_password_strength, create_jwt_token
from app.core.config import settings
from app.core.rate_limiter import pg_rate_limit

router = APIRouter(prefix="/auth")
from app.core.templates import templates

# ---------------------------------------------------------------------------
# Rate limit constants — enforced via PostgreSQL (shared across all workers)
# ---------------------------------------------------------------------------
_FP_LIMIT      = 5
_FP_WINDOW     = 15 * 60   # seconds
_LOGIN_LIMIT   = 10
_LOGIN_WINDOW  = 15 * 60   # seconds
_SIGNUP_LIMIT  = 5
_SIGNUP_WINDOW = 60 * 60   # 1 hour — account creation is expensive
_RESEND_LIMIT  = 3
_RESEND_WINDOW = 15 * 60   # seconds


def _get_client_ip(request: Request) -> str:
    """
    Return the real client IP, honoring X-Forwarded-For from trusted proxies
    (nginx, Caddy, a PaaS router).  Always takes the FIRST (leftmost) value — that's
    the original client before any intermediate proxies added themselves.

    Requires uvicorn to be started with --proxy-headers so Starlette populates
    request.client from X-Forwarded-For automatically; this helper is a belt-
    and-suspenders fallback that also works without that flag.
    """
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    """Display login page"""
    # If already logged in, redirect to dashboard
    user = get_current_user(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=302)

    # Fixed strings keyed off a flag, never reflected query text.
    if request.query_params.get("deleted"):
        notice = "Your account has been deleted."
    elif request.query_params.get("password_changed"):
        notice = ("Password updated and every session signed out. "
                  "Sign in again with your new password. API keys are unaffected.")
    else:
        notice = None
    return templates.TemplateResponse(
        "auth/login.html",
        {"request": request, "notice": notice}
    )


@router.post("/login")
async def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    remember_me: bool = Form(False)
):
    """Handle login form submission (accepts email or username)"""
    ip = _get_client_ip(request)
    if not pg_rate_limit("login", ip, _LOGIN_LIMIT, _LOGIN_WINDOW):
        return templates.TemplateResponse(
            "auth/login.html",
            {"request": request, "error": "Too many login attempts. Please wait 15 minutes.", "email": email},
            status_code=429,
        )

    try:
        # Authenticate user (works with both email and username)
        user = AuthService.authenticate_user(email, password)
        
        if not user:
            return templates.TemplateResponse(
                "auth/login.html",
                {
                    "request": request,
                    "error": "Invalid email/username or password",
                    "email": email
                },
                status_code=400
            )

        # Block login if email not verified
        if not user.get("is_verified"):
            return templates.TemplateResponse(
                "auth/login.html",
                {
                    "request": request,
                    "error": "Please verify your email address before logging in.",
                    "email": email,
                    "show_resend": True,
                },
                status_code=403
            )

        # Create session
        ip = _get_client_ip(request)
        ua = request.headers.get("user-agent", "")
        session_token = AuthService.create_session(
            user_id=user["id"],
            ip_address=ip,
            user_agent=ua,
            remember_me=remember_me
        )

        # Fire-and-forget login notification (don't block redirect)
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        send_login_notification_email(user["email"], user["username"], ip, ua, ts)

        # Create response with redirect
        response = RedirectResponse(url="/dashboard", status_code=302)

        # Set session cookie
        max_age = 30 * 24 * 60 * 60 if remember_me else 24 * 60 * 60
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=session_token,
            max_age=max_age,
            httponly=True,
            secure=settings.is_production(),
            samesite="strict",  # blocks all cross-site submissions; lax was insufficient
            path="/",
            # No domain= — required for __Host- prefix and prevents subdomain leakage
        )

        return response

    except Exception as e:
        print(f"[auth] login error for {email}: {type(e).__name__}: {e}")
        return templates.TemplateResponse(
            "auth/login.html",
            {"request": request, "error": "Something went wrong. Please try again.", "email": email},
            status_code=500,
        )


@router.get("/signup", response_class=HTMLResponse)
async def signup_page(request: Request):
    """Display signup page"""
    # If already logged in, redirect to dashboard
    user = get_current_user(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=302)
    
    return templates.TemplateResponse(
        "auth/signup.html",
        {"request": request}
    )


def _derive_username(email: str) -> str:
    """Generate a clean username from email if none supplied."""
    import re
    base = email.split("@")[0]
    base = re.sub(r"[^a-z0-9_]", "", base.lower()) or "user"
    return base[:30]  # cap at 30 chars


@router.post("/signup")
async def signup(
    request: Request,
    username: Optional[str] = Form(None),
    email: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    full_name: Optional[str] = Form(None)
):
    """Handle signup form submission"""
    # Rate limit account creation — 5 per IP per hour
    ip = _get_client_ip(request)
    if not pg_rate_limit("signup", ip, _SIGNUP_LIMIT, _SIGNUP_WINDOW):
        return templates.TemplateResponse(
            "auth/signup.html",
            {
                "request": request,
                "error": "Too many accounts created from this IP. Please try again later.",
                "username": username,
                "email": email,
                "full_name": full_name,
            },
            status_code=429,
        )

    try:
        # Auto-generate username from email if not provided
        auto_username = not username or not username.strip()
        if auto_username:
            username = _derive_username(email)

        # Validate passwords match
        if password != confirm_password:
            return templates.TemplateResponse(
                "auth/signup.html",
                {
                    "request": request,
                    "error": "Passwords do not match",
                    "username": username,
                    "email": email,
                    "full_name": full_name
                },
                status_code=400
            )

        # Validate password strength
        is_valid, pw_error = validate_password_strength(password)
        if not is_valid:
            return templates.TemplateResponse(
                "auth/signup.html",
                {
                    "request": request,
                    "error": pw_error,
                    "username": username,
                    "email": email,
                    "full_name": full_name
                },
                status_code=400
            )

        # Create user
        user = AuthService.create_user(
            username=username,
            email=email,
            password=password,
            full_name=full_name if full_name else None,
            auto_username=auto_username,
        )
        
        # ── Auto-connect demo database (if configured) ──────────────
        if settings.demo_db_host:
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
                    skip_test=True,  # credentials are known-good, skip live test
                    is_demo=True,
                )
            except Exception as e:
                print(f"[Demo DB] Auto-connect failed for user {user['id']}: {e}")

        # ── Email verification (ALWAYS required — never auto-verify) ──────────
        # Verification is enforced before login (web login + /auth/token both gate on
        # is_verified). We never mark a user verified at signup, regardless of
        # environment. Local dev with no email service gets an inline verify URL
        # below so signup→login stays testable. Production MUST have RESEND_API_KEY
        # set, otherwise the verification email can't send and signups can't complete.
        verification_token = AuthService.create_email_verification_token(user["id"])
        print(f"[auth] created verification token for {user['email']}")
        sent = send_verification_email(user["email"], verification_token)

        if not sent and settings.is_development():
            # Dev fallback: show the verification URL inline so you can test without Resend
            verify_url = f"{settings.app_url.rstrip('/')}/auth/verify-email?token={verification_token}"
            return templates.TemplateResponse(
                "auth/verify_email_sent.html",
                {"request": request, "email": user["email"], "dev_verify_url": verify_url}
            )

        return templates.TemplateResponse(
            "auth/verify_email_sent.html",
            {"request": request, "email": user["email"]}
        )
    
    except ValueError as e:
        msg = str(e)

        # ── Email-enumeration defense ──────────────────────────────────────
        # If the email is already registered we must NOT tell the caller —
        # otherwise an attacker can use this endpoint as a "does X have an
        # OrbixAPI account?" oracle. Instead:
        #   1. Burn the bcrypt time so the response time matches the
        #      success path (which hashes the password).
        #   2. Send the real account owner a notification ("someone tried
        #      to sign up with your email") so they get the truth out-of-band.
        #   3. Return the SAME response as a successful signup. Byte-identical
        #      in production (in dev there's a missing dev_verify_url, but
        #      that branch only fires when RESEND_API_KEY isn't set).
        if msg == "Email already exists":
            from app.core.security import hash_password as _burn
            try:
                _burn(password)  # equalize timing with success path
            except Exception:
                pass
            try:
                send_signup_attempted_email(email)
            except Exception as send_err:
                # Never let an email failure leak through as a different
                # response shape. Log and continue.
                print(f"[auth] signup-attempted notification failed for {email}: "
                      f"{type(send_err).__name__}: {send_err}")
            return templates.TemplateResponse(
                "auth/verify_email_sent.html",
                {"request": request, "email": email}
            )
        # ────────────────────────────────────────────────────────────────────

        # Username collision (manual username only — auto-derived usernames
        # are auto-suffixed in create_user) or other validation errors. In
        # this branch the email was new, so there's nothing to enumerate.
        return templates.TemplateResponse(
            "auth/signup.html",
            {
                "request": request,
                "error": msg,
                "username": username,
                "email": email,
                "full_name": full_name
            },
            status_code=400
        )

    except Exception as e:
        print(f"[auth] signup error for {email}: {type(e).__name__}: {e}")
        return templates.TemplateResponse(
            "auth/signup.html",
            {"request": request, "error": "Something went wrong. Please try again.", "username": username, "email": email},
            status_code=500,
        )


@router.get("/logout")
async def logout(request: Request):
    """Handle logout"""
    # Get session token
    session_token = request.cookies.get(SESSION_COOKIE_NAME)

    if session_token:
        AuthService.logout(session_token)

    response = RedirectResponse(url="/auth/login", status_code=302)
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    
    return response


@router.get("/forgot-password", response_class=HTMLResponse)
async def forgot_password_page(request: Request):
    """Display forgot password page"""
    return templates.TemplateResponse(
        "auth/forgot_password.html",
        {"request": request}
    )


@router.post("/forgot-password")
async def forgot_password(
    request: Request,
    email: str = Form(...)
):
    """Handle forgot password form submission"""
    ip = _get_client_ip(request)
    if not pg_rate_limit("forgot_password", ip, _FP_LIMIT, _FP_WINDOW):
        return templates.TemplateResponse(
            "auth/forgot_password.html",
            {
                "request": request,
                "error": "Too many requests. Please wait 15 minutes before trying again.",
                "email": email,
            },
            status_code=429,
        )

    try:
        result = AuthService.create_password_reset_token(email)

        if result:
            token, otp = result
            sent = send_password_reset_email(email, token, otp_code=otp)
            if not sent and settings.is_development():
                reset_url = f"{settings.app_url.rstrip('/')}/auth/reset-password?token={token}"
                return templates.TemplateResponse(
                    "auth/forgot_password_success.html",
                    {"request": request, "email": email, "dev_reset_url": reset_url, "dev_otp": otp}
                )

        # Always show the same success page — prevents user enumeration.
        return templates.TemplateResponse(
            "auth/forgot_password_success.html",
            {"request": request, "email": email}
        )

    except Exception as e:
        print(f"[auth] forgot_password error: {e}")
        return templates.TemplateResponse(
            "auth/forgot_password.html",
            {"request": request, "error": "Something went wrong. Please try again.", "email": email},
            status_code=500
        )


@router.get("/reset-password", response_class=HTMLResponse)
async def reset_password_page(request: Request, token: str = "", otp: str = ""):
    """Display reset password page. Accepts either ?token=... or ?otp=... (6-digit code)."""
    return templates.TemplateResponse(
        "auth/reset_password.html",
        {"request": request, "token": token, "otp": otp}
    )


@router.post("/reset-password")
async def reset_password(
    request: Request,
    token: str = Form(default=""),
    otp_code: str = Form(default=""),
    new_password: str = Form(...),
    confirm_password: str = Form(...)
):
    """Handle reset password form submission. Accepts full token or 6-digit OTP code."""
    def _error(msg: str):
        return templates.TemplateResponse(
            "auth/reset_password.html",
            {"request": request, "token": token, "otp": otp_code, "error": msg},
            status_code=400
        )

    try:
        if not token and not otp_code:
            return _error("Missing reset token or code.")

        if new_password != confirm_password:
            return _error("Passwords do not match")

        is_valid, pw_error = validate_password_strength(new_password)
        if not is_valid:
            return _error(pw_error)

        user_id = AuthService.reset_password(token, new_password, otp_code=otp_code)

        if user_id:
            # Send password changed notification
            user_info = AuthService.get_user_info_by_id(user_id)
            if user_info:
                ip = _get_client_ip(request)
                ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                send_password_changed_email(user_info["email"], user_info["username"], ip, ts)
            return templates.TemplateResponse(
                "auth/reset_password_success.html",
                {"request": request}
            )

        return _error("Invalid or expired reset token")

    except ValueError as e:
        return _error(str(e))

    except Exception as e:
        print(f"[auth] reset_password error: {type(e).__name__}: {e}")
        return templates.TemplateResponse(
            "auth/reset_password.html",
            {"request": request, "token": token, "error": "Something went wrong. Please try again."},
            status_code=500,
        )


@router.post("/token")
async def get_jwt_token(request: Request):
    """
    Issue a JWT token for API authentication.
    Accepts JSON: {"username": "...", "password": "..."}
    Returns: {"access_token": "...", "token_type": "bearer", "expires_in": 3600}
    """
    ip = _get_client_ip(request)
    if not pg_rate_limit("login", ip, _LOGIN_LIMIT, _LOGIN_WINDOW):
        return JSONResponse(
            {"error": "Too many requests. Please wait 15 minutes."},
            status_code=429,
        )

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    username = body.get("username") or body.get("email")
    password = body.get("password")

    if not username or not password:
        return JSONResponse(
            {"error": "username and password are required"},
            status_code=400,
        )

    user = AuthService.authenticate_user(username, password)
    if not user:
        return JSONResponse(
            {"error": "Invalid credentials"},
            status_code=401,
        )

    # Block tokens for unverified accounts — same gate as web login.
    if not user.get("is_verified"):
        return JSONResponse(
            {"error": "Email not verified. Please verify your email before requesting a token."},
            status_code=403,
        )

    token = create_jwt_token(user["id"], expires_minutes=60)

    return JSONResponse({
        "access_token": token,
        "token_type": "bearer",
        "expires_in": 3600,
    })


@router.get("/verify-email", response_class=HTMLResponse)
async def verify_email_page(request: Request, token: str):
    """
    Render the email-verification confirmation page.

    This GET is intentionally SAFE — it makes NO state change. Email security
    scanners (Microsoft Safe Links, Gmail, Proofpoint, Barracuda, etc.)
    automatically fetch every link in an incoming email; if verification ran on
    GET, the scanner would verify the account before the human ever clicked.
    Verification happens only on the POST below — a form submit that scanners
    do not perform.
    """
    return templates.TemplateResponse(
        "auth/verify_email_confirm.html",
        {"request": request, "token": token},
    )


@router.post("/verify-email", response_class=HTMLResponse)
async def verify_email_confirm(request: Request, token: str = Form(...)):
    """Verify the email — only on an explicit human form submit (not a scanner GET)."""
    user_info = AuthService.verify_email_token(token)
    if user_info:
        send_welcome_email(user_info["email"], user_info["username"])
        return templates.TemplateResponse(
            "auth/verify_email_success.html",
            {"request": request}
        )
    return templates.TemplateResponse(
        "auth/verify_email_sent.html",
        {
            "request": request,
            "error": "This verification link is invalid or has expired. Request a new one below.",
        },
        status_code=400,
    )


@router.post("/resend-verification")
async def resend_verification(request: Request, email: str = Form(...)):
    """Re-send the verification email to the given address."""
    ip = _get_client_ip(request)
    if not pg_rate_limit("resend_verification", ip, _RESEND_LIMIT, _RESEND_WINDOW):
        return templates.TemplateResponse(
            "auth/verify_email_sent.html",
            {
                "request": request,
                "email": email,
                "error": "Too many requests. Please wait 15 minutes before trying again.",
            },
            status_code=429,
        )

    user = AuthService.get_user_by_email(email)

    # Always return the same page — don't reveal whether the email is registered
    if user and not user["email_verified"]:
        verification_token = AuthService.create_email_verification_token(user["id"])
        sent = send_verification_email(email, verification_token)
        if not sent and settings.is_development():
            verify_url = f"{settings.app_url.rstrip('/')}/auth/verify-email?token={verification_token}"
            return templates.TemplateResponse(
                "auth/verify_email_sent.html",
                {"request": request, "email": email, "dev_verify_url": verify_url, "resent": True}
            )

    return templates.TemplateResponse(
        "auth/verify_email_sent.html",
        {"request": request, "email": email, "resent": True}
    )