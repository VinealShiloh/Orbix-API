# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Database Engine Management
Handles database connections with proper pooling.

Three engine kinds:
  * platform_engine  — owner/bypass role. Used by background tasks, admin
                        routes, pre-auth lookups (login, validate_session,
                        validate_key, webhook handler). Bypasses RLS.
  * request_engine   — RLS-enforced role (orbix_app once env is flipped).
                        Used via user_scoped_transaction(user_id) for any
                        query that returns or modifies one user's data.
  * user_database_*  — engines into the user's OWN data warehouse (not the
                        Orbix platform DB). Unrelated to RLS.
"""

import logging
import threading
from contextlib import contextmanager
from sqlalchemy import create_engine, Engine, event
from sqlalchemy.pool import QueuePool
from typing import Dict, Optional
from app.core.config import settings

log = logging.getLogger(__name__)


# Global engine cache
_platform_engine: Optional[Engine] = None
_request_engine:  Optional[Engine] = None
_user_engines: Dict[str, Engine] = {}
_engines_lock = threading.Lock()   # guards all three caches above


def get_platform_engine() -> Engine:
    """
    Get platform database engine (singleton)
    
    This is the main database where users, APIs, and logs are stored.
    Uses connection pooling for optimal performance.
    
    Returns:
        SQLAlchemy Engine instance
    """
    global _platform_engine

    if _platform_engine is not None:
        return _platform_engine

    with _engines_lock:
        if _platform_engine is not None:   # double-checked inside lock
            return _platform_engine
        _platform_engine = create_engine(
            settings.database_url,
            poolclass=QueuePool,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout,
            pool_recycle=settings.db_pool_recycle,
            pool_pre_ping=True,  # Verify connections before use
            echo=False,  # Never log SQL — bound params include credentials/PII
        )
        
        # Add connection event listeners for debugging
        if settings.debug:
            @event.listens_for(_platform_engine, "connect")
            def receive_connect(dbapi_conn, connection_record):
                log.debug("[DB] New connection to platform database")

    return _platform_engine


def get_request_engine() -> Engine:
    """
    Singleton engine for per-request, user-scoped queries.

    Connects as the role declared in `settings.platform_db_app_user`
    (orbix_app once env is flipped). Until that env is set it falls back to
    the platform DB user — so this function is safe to call today and gives
    the same behavior as `get_platform_engine`.

    Caller must use `user_scoped_transaction(user_id)` (below) rather than
    calling `engine.begin()` / `engine.connect()` directly — that's the only
    pattern that issues `SET LOCAL app.user_id` so RLS policies fire.
    """
    global _request_engine
    if _request_engine is not None:
        return _request_engine
    with _engines_lock:
        if _request_engine is not None:
            return _request_engine
        _request_engine = create_engine(
            settings.request_database_url,
            poolclass=QueuePool,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout,
            pool_recycle=settings.db_pool_recycle,
            pool_pre_ping=True,
            echo=False,
        )
    return _request_engine


@contextmanager
def user_scoped_transaction(user_id: int):
    """
    Open a transaction on the request-engine and set `app.user_id` for the
    duration of the transaction. RLS policies on every multi-tenant table
    use this value via `app_current_user_id()` (defined in migration 015).

    Usage:
        with user_scoped_transaction(user_id) as conn:
            rows = conn.execute(text("SELECT ... FROM generated_apis ...")).fetchall()

    Guarantees:
      * `SET LOCAL` clears on COMMIT/ROLLBACK — no leakage across pooled
        connections.
      * `user_id` is forced through `int()` — defense against any path that
        somehow lets untrusted input reach this function.
      * Exceptions inside the `with` block trigger a rollback automatically
        (SQLAlchemy `engine.begin()` semantics).

    Anti-pattern: do NOT mix this with `engine.connect()` for the same
    logical operation. All reads + writes for one request go in one
    user_scoped_transaction so `SET LOCAL` covers them.
    """
    # Defense-in-depth: int() raises if user_id is anything non-numeric.
    # Even though every caller already passes a known int, this prevents
    # SQL injection in the unlikely case of a wiring mistake.
    safe_uid = int(user_id)
    eng = get_request_engine()
    with eng.begin() as conn:
        # exec_driver_sql skips SQLAlchemy bind-param parsing — important
        # because PostgreSQL doesn't accept parameters in SET statements.
        # The int() above is what makes string interpolation safe here.
        conn.exec_driver_sql(f"SET LOCAL app.user_id = '{safe_uid}'")
        yield conn


def get_user_database_engine(
    host: str,
    port: int,
    database: str,
    username: str,
    password: str,
    db_type: str = "postgresql"
) -> Engine:
    """
    Get engine for user's external database
    
    Args:
        host: Database host
        port: Database port
        database: Database name
        username: Database username
        password: Database password
        db_type: Database type (postgresql, mysql, etc.)
    
    Returns:
        SQLAlchemy Engine instance
    
    Note:
        Engines are cached by connection string to avoid creating
        duplicate connections for the same database.
    """
    # Build connection URL via driver
    from app.drivers import get_sql_driver
    driver = get_sql_driver(db_type)
    url = driver.build_connection_url(host, port, database, username, password)
    
    with _engines_lock:
        if url in _user_engines:
            return _user_engines[url]

        # Server-side statement timeout, in the user's own database's dialect.
        # Without it one slow query against a large unindexed table holds a
        # worker open indefinitely — a reliability bug for self-hosters and a
        # denial-of-service surface for anyone exposing an endpoint publicly.
        connect_args = {}
        if settings.query_timeout_seconds > 0:
            connect_args = driver.timeout_connect_args(settings.query_timeout_seconds)

        engine = create_engine(
            url,
            poolclass=QueuePool,
            pool_size=5,
            max_overflow=10,
            pool_timeout=30,
            pool_recycle=3600,
            pool_pre_ping=True,
            echo=False,
            connect_args=connect_args,
        )
        _user_engines[url] = engine
        return engine



def evict_user_engine(host: str, port: int, database: str, username: str, password: str, db_type: str = "postgresql") -> None:
    """Remove a cached user engine (call after connection update/delete)."""
    from app.drivers import get_sql_driver
    driver = get_sql_driver(db_type)
    url = driver.build_connection_url(host, port, database, username, password)
    with _engines_lock:
        engine = _user_engines.pop(url, None)
    if engine:
        try:
            engine.dispose()
        except Exception:
            pass


def close_all_engines():
    """
    Close all database engines
    
    Should be called on application shutdown to properly
    close all database connections.
    """
    global _platform_engine, _request_engine, _user_engines

    if _platform_engine:
        _platform_engine.dispose()
        _platform_engine = None
        log.info("[DB] Platform engine closed")

    if _request_engine:
        _request_engine.dispose()
        _request_engine = None
        log.info("[DB] Request engine closed")

    for url, engine in _user_engines.items():
        engine.dispose()

    _user_engines.clear()
    log.info("[DB] All user engines closed")


def get_engine_stats() -> Dict:
    """
    Get connection pool statistics for monitoring
    
    Returns:
        Dictionary with pool statistics
    """
    stats = {
        "platform_engine": None,
        "user_engines_count": len(_user_engines),
        "user_engines": []
    }
    
    if _platform_engine:
        pool = _platform_engine.pool
        stats["platform_engine"] = {
            "size": pool.size(),
            "checked_in": pool.checkedin(),
            "checked_out": pool.checkedout(),
            "overflow": pool.overflow(),
        }
    
    for url, engine in _user_engines.items():
        pool = engine.pool
        # Mask password in URL for security
        safe_url = url.split('@')[1] if '@' in url else url
        stats["user_engines"].append({
            "url": safe_url,
            "size": pool.size(),
            "checked_in": pool.checkedin(),
            "checked_out": pool.checkedout(),
        })
    
    return stats