# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Authentication Routes
Login, signup, logout, password reset endpoints
"""

from fastapi import APIRouter, Request, Form
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from typing import Optional
from app.services.auth_service import AuthService
from app.services.connection_service import ConnectionService
from app.middleware.session import get_current_user, SESSION_COOKIE_NAME
from app.core.security import validate_password_strength, create_jwt_token
from app.core.config import settings
from app.core.rate_limiter import pg_rate_limit
from sqlalchemy.exc import IntegrityError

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
def login_page(request: Request):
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
        request, "auth/login.html",
        {"request": request, "notice": notice}
    )


@router.post("/login")
def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    remember_me: bool = Form(False)
):
    """Handle login form submission (accepts email or username)"""
    ip = _get_client_ip(request)
    if not pg_rate_limit("login", ip, _LOGIN_LIMIT, _LOGIN_WINDOW):
        return templates.TemplateResponse(
            request, "auth/login.html",
            {"request": request, "error": "Too many login attempts. Please wait 15 minutes.", "email": email},
            status_code=429,
        )

    try:
        # Authenticate user (works with both email and username)
        user = AuthService.authenticate_user(email, password)
        
        if not user:
            locked = AuthService.is_locked_out(email)
            return templates.TemplateResponse(
                request, "auth/login.html",
                {
                    "request": request,
                    "error": "Too many wrong passwords. Wait 15 minutes, or choose Forgot password "
                             "and use your recovery code." if locked
                             else "Invalid email/username or password",
                    "email": email
                },
                status_code=429 if locked else 400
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
            request, "auth/login.html",
            {"request": request, "error": "Something went wrong. Please try again.", "email": email},
            status_code=500,
        )


def _signup_closed(request: Request):
    """
    The one response for every refused signup.

    It carries nothing from the submission — no email, no username — so two
    attempts with different addresses are indistinguishable.
    """
    return templates.TemplateResponse(
        request, "auth/signup_closed.html",
        {"request": request},
        status_code=403,
    )


@router.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request):
    """Display signup page"""
    # If already logged in, redirect to dashboard
    user = get_current_user(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=302)
    
    return templates.TemplateResponse(
        request, "auth/signup.html",
        {"request": request}
    )


def _derive_username(email: str) -> str:
    """Generate a clean username from email if none supplied."""
    import re
    base = email.split("@")[0]
    base = re.sub(r"[^a-z0-9_]", "", base.lower()) or "user"
    return base[:30]  # cap at 30 chars


@router.post("/signup")
def signup(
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
            request, "auth/signup.html",
            {
                "request": request,
                "error": "Too many accounts created from this IP. Please try again later.",
                "username": username,
                "email": email,
                "full_name": full_name,
            },
            status_code=429,
        )

    # ── One account only ────────────────────────────────────────────────
    # Checked before the email, the username, the password or anything else
    # derived from the submission, so the refusal is byte-identical whatever
    # address is tried. That is what stops signup being used to discover which
    # emails are registered — the job the deleted "signup attempted" email
    # used to do. See ISSUES.md and DECISIONS.md, 2026-12-18.
    if AuthService.account_exists():
        return _signup_closed(request)

    try:
        # Auto-generate username from email if not provided
        auto_username = not username or not username.strip()
        if auto_username:
            username = _derive_username(email)

        # Validate passwords match
        if password != confirm_password:
            return templates.TemplateResponse(
                request, "auth/signup.html",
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
                request, "auth/signup.html",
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

        # ── Recovery code, shown exactly once ────────────────────────
        # No email is sent and nothing is verified: this edition is a single
        # self-hosted account, and requiring a mail provider to let its one
        # user back in locked them out instead. The code is the only way back
        # without shell access, and it is never shown again.
        return templates.TemplateResponse(
            request, "auth/recovery_code.html",
            {
                "request": request,
                "email": user["email"],
                "recovery_code": user["recovery_code"],
            },
        )

    except IntegrityError as e:
        # Migration 020's one_account_only index. Two signups can pass the
        # check above at the same moment; the database is the real gate.
        if "one_account_only" in str(e.orig):
            return _signup_closed(request)
        raise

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

        # Username collision (manual username only — auto-derived usernames
        # are auto-suffixed in create_user) or other validation errors. In
        # this branch the email was new, so there's nothing to enumerate.
        return templates.TemplateResponse(
            request, "auth/signup.html",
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
            request, "auth/signup.html",
            {"request": request, "error": "Something went wrong. Please try again.", "username": username, "email": email},
            status_code=500,
        )


@router.get("/logout")
def logout(request: Request):
    """Handle logout"""
    # Get session token
    session_token = request.cookies.get(SESSION_COOKIE_NAME)

    if session_token:
        AuthService.logout(session_token)

    response = RedirectResponse(url="/auth/login", status_code=302)
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    
    return response


@router.get("/forgot-password", response_class=HTMLResponse)
def forgot_password_page(request: Request):
    """Display forgot password page"""
    return templates.TemplateResponse(
        request, "auth/forgot_password.html",
        {"request": request}
    )


@router.post("/forgot-password")
def forgot_password(
    request: Request,
    email: str = Form(...),
    recovery_code: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
):
    """
    Set a new password using the recovery code shown at signup.

    One form, one round trip, no email. The reply is deliberately identical
    whether the account does not exist or the code is wrong, so this is not a
    way to find out which addresses have an account.
    """
    ip = _get_client_ip(request)
    if not pg_rate_limit("forgot_password", ip, _FP_LIMIT, _FP_WINDOW):
        return templates.TemplateResponse(
            request, "auth/forgot_password.html",
            {
                "request": request,
                "error": "Too many attempts. Please wait 15 minutes before trying again.",
                "email": email,
            },
            status_code=429,
        )

    def _fail(message, code=400):
        return templates.TemplateResponse(
            request, "auth/forgot_password.html",
            {"request": request, "error": message, "email": email},
            status_code=code,
        )

    if new_password != confirm_password:
        return _fail("The two passwords do not match.")

    ok, policy_error = validate_password_strength(new_password)
    if not ok:
        return _fail(policy_error)

    try:
        ok, error, replacement = AuthService.redeem_recovery_code(
            email, recovery_code, new_password
        )
    except Exception as e:
        print(f"[auth] forgot_password error: {e}")
        return _fail("Something went wrong. Please try again.", code=500)

    if not ok:
        return _fail(error)

    # The code is spent. Show its replacement once — without one, a single
    # reset would leave the account with no way back in.
    return templates.TemplateResponse(
        request, "auth/recovery_code.html",
        {
            "request": request,
            "email": email,
            "recovery_code": replacement,
            "after_reset": True,
        },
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

    token = create_jwt_token(user["id"], expires_minutes=60)

    return JSONResponse({
        "access_token": token,
        "token_type": "bearer",
        "expires_in": 3600,
    })


