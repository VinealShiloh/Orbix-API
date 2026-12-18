# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Main Application
FastAPI application entry point
"""

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
import asyncio
import logging
from contextlib import asynccontextmanager

from sqlalchemy import text
from app.core.config import settings
from app.core.engine import close_all_engines, get_platform_engine
from app.core.logging_config import setup_logging
from app.routes import auth, dashboard, connections, generator, api_proxy, docs, api_keys, analytics, graphql_proxy, scheduler, admin, settings as settings_routes
from app.middleware.session import SessionMiddleware

# Configure logging before anything emits a record, then wire up Sentry.
setup_logging()
log = logging.getLogger("orbixapi")

if settings.sentry_dsn:
    import sentry_sdk
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.environment,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        send_default_pii=False,
    )
    log.info("Sentry initialized (environment=%s)", settings.environment)


class CsrfMiddleware(BaseHTTPMiddleware):
    """
    CSRF protection via Origin / Referer validation.

    State-mutating methods (POST, PUT, PATCH, DELETE) must originate from the
    same host as the server.  We compare Origin/Referer against the Host header
    so this works on any domain (localhost, a PaaS host, a custom domain) without
    extra config — no more ALLOWED_ORIGINS false-positives.

    Exempted paths (prefix-matched):
      /api/*           — REST API proxy, API-key authenticated
      /graphql/*       — GraphQL proxy, API-key authenticated
    """

    from urllib.parse import urlparse as _urlparse

    # Routes used by external clients — no CSRF check needed
    _EXEMPT_PREFIXES = ("/api/", "/graphql/", "/auth/token")
    _GUARDED_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

    async def dispatch(self, request: Request, call_next):
        if request.method in self._GUARDED_METHODS:
            path = request.url.path
            if not any(path.startswith(p) for p in self._EXEMPT_PREFIXES):
                # Server's own host (e.g. "api.example.com" or "localhost:8000")
                server_host = request.headers.get("host", "")

                def same_host(url_str: str) -> bool:
                    """True when url_str's netloc matches the server host."""
                    if not url_str:
                        return False
                    from urllib.parse import urlparse
                    return urlparse(url_str).netloc == server_host

                origin_ok  = same_host(request.headers.get("origin", ""))
                referer_ok = same_host(request.headers.get("referer", ""))
                # AJAX calls without Origin/Referer can send X-Requested-With instead
                xhr_ok = request.headers.get("x-requested-with", "").lower() == "xmlhttprequest"

                if not (origin_ok or referer_ok or xhr_ok):
                    return JSONResponse(
                        {"detail": "CSRF check failed"},
                        status_code=403,
                    )

        return await call_next(request)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """
    Adds standard security response headers to every response.
    These prevent XSS, clickjacking, MIME sniffing, and info leakage.
    """

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        # HSTS — only on HTTPS; the reverse proxy in front handles TLS termination
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        # CSP: block inline scripts except trusted CDNs (Tailwind, Google Fonts, Material Icons)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data: https://cdn.jsdelivr.net https://avatars.githubusercontent.com; "
            "connect-src 'self'; "
            "frame-ancestors 'none';"
        )
        return response


async def _session_cleanup_loop():
    """Periodically clean up expired sessions and reset tokens"""
    while True:
        await asyncio.sleep(3600)  # every hour
        try:
            engine = get_platform_engine()
            with engine.begin() as conn:
                deleted = conn.execute(
                    text("DELETE FROM user_sessions WHERE expires_at < NOW()")
                ).rowcount
                if deleted:
                    log.info(f"[Cleanup] Removed {deleted} expired sessions")
                tokens = conn.execute(
                    text("DELETE FROM password_reset_tokens WHERE expires_at < NOW() AND used_at IS NULL")
                ).rowcount
                if tokens:
                    log.info(f"[Cleanup] Removed {tokens} expired reset tokens")
                rl_rows = conn.execute(
                    text("DELETE FROM rate_limit_attempts WHERE attempted_at < NOW() - INTERVAL '24 hours'")
                ).rowcount
                if rl_rows:
                    log.info(f"[Cleanup] Removed {rl_rows} stale rate limit rows")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception(f"[Cleanup] Error: {e}")


async def _scheduler_loop():
    """
    Runs every 60 seconds. Finds all active scheduled jobs whose next_run_at
    is now or past, executes each in a thread pool to avoid blocking the event
    loop, then next_run_at is advanced by refresh_interval_seconds inside run_job().
    """
    import concurrent.futures
    from app.services import scheduler_service as sched_svc

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="sched")
    loop = asyncio.get_event_loop()

    while True:
        await asyncio.sleep(60)
        try:
            due = sched_svc.get_due_jobs()
            if due:
                log.info(f"[Scheduler] Running {len(due)} due job(s)")
            for job in due:
                loop.run_in_executor(executor, sched_svc.run_job, job)
        except asyncio.CancelledError:
            executor.shutdown(wait=False)
            raise
        except Exception as e:
            log.exception(f"[Scheduler] Tick error: {e}")


async def _partition_maintenance_loop():
    """
    Nightly task: ensure next month's api_logs partition exists before the
    month rolls over, and drop partitions older than the retention window.
    Runs every 24 hours — safe to run more often (uses CREATE TABLE IF NOT EXISTS).
    """
    while True:
        await asyncio.sleep(86400)  # every 24 hours
        try:
            from app.utils.partition_manager import ensure_partitions, drop_old_partitions
            created = ensure_partitions(lookahead=2)
            if created:
                log.info(f"[Partitions] Created: {created}")
            dropped = drop_old_partitions(retain_months=3)
            if dropped:
                log.info(f"[Partitions] Dropped: {dropped}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception(f"[Partitions] Maintenance error: {e}")


async def _resilient_task(coro_fn, name: str):
    """Wrap a background loop so unexpected crashes restart it after 60 seconds."""
    while True:
        try:
            await coro_fn()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception(f"[{name}] Crashed unexpectedly: {e} — restarting in 60s")
            await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan events"""
    # Startup
    log.info("OrbixAPI starting up...")
    log.info(f"Environment: {settings.environment}")
    log.info(f"Debug mode: {settings.debug}")

    # Apply pending migrations BEFORE anything else touches the schema.
    # Fails loud if a migration errors — the app deliberately does not
    # boot on a partially-applied schema. See scripts/apply_migrations.py
    # for the brownfield-init story and tasks/lessons.md → is_demo
    # incident for why this exists.
    from scripts.apply_migrations import run as apply_migrations
    apply_migrations()

    # RLS enforcement status — single grep-friendly line so ops can verify
    # at a glance whether row-level security is active in this deploy.
    try:
        from app.core.engine import get_request_engine
        platform_user = get_platform_engine().url.username
        request_user  = get_request_engine().url.username
        rls_active    = (platform_user != request_user)
        log.info(
            "RLS_STATUS active=%s platform_user=%s request_user=%s "
            "(set PLATFORM_DB_APP_USER + PLATFORM_DB_APP_PASSWORD to enforce)",
            rls_active, platform_user, request_user,
        )
    except Exception as e:
        log.warning(f"RLS status probe failed (non-fatal): {e}")

    # Initial cleanup of expired sessions — intentionally uses the bypass
    # role: cleanup runs across all users, no single user_id to scope to.
    try:
        engine = get_platform_engine()
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM user_sessions WHERE expires_at < NOW()"))
        log.info("Expired sessions cleaned up")
    except Exception as e:
        log.warning(f"Session cleanup skipped: {e}")

    # Ensure api_logs partitions exist for current + next 2 months
    try:
        from app.utils.partition_manager import ensure_partitions
        created = ensure_partitions(lookahead=2)
        if created:
            log.info(f"[Partitions] Created on startup: {created}")
        log.info("api_logs partitions verified")
    except Exception as e:
        log.warning(f"Partition setup skipped: {e}")

    # Start background tasks (wrapped for auto-restart on unexpected crash)
    cleanup_task = asyncio.create_task(_resilient_task(_session_cleanup_loop, "Cleanup"))
    partition_task = asyncio.create_task(_resilient_task(_partition_maintenance_loop, "Partitions"))
    scheduler_task = asyncio.create_task(_resilient_task(_scheduler_loop, "Scheduler"))

    yield

    # Shutdown
    cleanup_task.cancel()
    partition_task.cancel()
    scheduler_task.cancel()
    log.info("OrbixAPI shutting down...")
    close_all_engines()
    log.info("All database connections closed")


# Create FastAPI application
app = FastAPI(
    title="OrbixAPI Platform",
    description="Generate REST APIs from any PostgreSQL database instantly",
    version="1.0.0",
    docs_url="/swagger" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    lifespan=lifespan,
    #redirect_slashes=False
)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Security Headers Middleware (outermost — applied to all responses)
app.add_middleware(SecurityHeadersMiddleware)

# CSRF Middleware — validates Origin/Referer on state-mutating requests
app.add_middleware(CsrfMiddleware)

# Session Middleware
app.add_middleware(SessionMiddleware)

# Static files
app.mount("/static", StaticFiles(directory="app/static"), name="static")

# Templates — one shared environment, see app/core/templates.py
from app.core.templates import templates

# Include routers
# NOTE: scheduler MUST be registered before api_proxy — the proxy has a catch-all
# /{path:path} route under /api that would swallow /api/scheduler/* otherwise.
app.include_router(auth.router, tags=["Authentication"])
app.include_router(dashboard.router, prefix="/dashboard", tags=["Dashboard"])
app.include_router(connections.router, prefix="/connections", tags=["Connections"])
app.include_router(generator.router, prefix="/generator", tags=["API Generator"])
app.include_router(api_keys.router, prefix="/api-keys", tags=["API Keys"])
app.include_router(scheduler.router, tags=["Scheduler"])          # must be before api_proxy
app.include_router(api_proxy.router, prefix="/api", tags=["Generated APIs"])
app.include_router(analytics.router, prefix="/analytics", tags=["Analytics"])
app.include_router(docs.router, prefix="/docs", tags=["Documentation"])
app.include_router(graphql_proxy.router, prefix="/graphql", tags=["GraphQL APIs"])
app.include_router(admin.router, prefix="/monitoring", tags=["Monitoring"])
app.include_router(settings_routes.router, prefix="/settings", tags=["Account Settings"])


@app.get("/", include_in_schema=False)
async def root(request: Request):
    """Root endpoint — a signpost, not a page.

    Orbix is self-hosted and open source: whoever reaches this container
    already chose to run it, so there is nobody to sell to here. The
    repository README is the landing page. A visitor goes to sign-in, a
    signed-in user to their dashboard.

    A real 303 rather than the meta-refresh this used to serve, so the
    browser does not keep an empty "Redirecting..." page in its history.
    """
    from app.middleware.session import get_current_user

    user = get_current_user(request)
    return RedirectResponse(url="/dashboard" if user else "/auth/login",
                            status_code=303)


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    """Browsers auto-request /favicon.ico for every page — serve the brand SVG."""
    return RedirectResponse(url="/static/favicon.svg")


@app.get("/health")
async def health_check():
    """
    Health check endpoint — used by Docker HEALTHCHECK, load balancers, PaaS hosts.
    Always returns 200 so the container is never killed by a DB blip.
    DB status is reported in the body for observability.
    """
    db_status = "connected"
    try:
        engine = get_platform_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        db_status = "error"

    return JSONResponse(
        {
            "status":   "healthy" if db_status == "connected" else "degraded",
            "database": db_status,
        },
        status_code=200,
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host=settings.app_host,
        port=settings.app_port,
        reload=settings.debug
    )