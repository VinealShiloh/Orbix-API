"""
OrbixAPI - API Service
Business logic for API generation and management
"""

import time
import threading
from sqlalchemy import text
from typing import Optional, List, Dict, Any
from app.core.engine import get_platform_engine, user_scoped_transaction
from app.services.connection_service import ConnectionService
from app.drivers import get_driver

# ---------------------------------------------------------------------------
# In-process TTL cache for get_api_by_base_path()
# Avoids a platform DB round-trip + Fernet decrypt on every proxy request.
# TTL of 60 s means a toggled/deleted API stops serving within one minute.
# ---------------------------------------------------------------------------
_API_CACHE_TTL = 60  # seconds
_api_path_cache: Dict[str, tuple] = {}  # base_path -> (api_config | None, expires_at)
_cache_lock = threading.Lock()


def _cache_get(base_path: str):
    """Return cached api config or _MISS sentinel. None means 'known 404'."""
    with _cache_lock:
        entry = _api_path_cache.get(base_path)
        if entry is None:
            return _MISS
        config, expires_at = entry
        if time.monotonic() < expires_at:
            return config
        del _api_path_cache[base_path]
        return _MISS


def _cache_set(base_path: str, config):
    with _cache_lock:
        _api_path_cache[base_path] = (config, time.monotonic() + _API_CACHE_TTL)


def _cache_invalidate(base_path: str):
    with _cache_lock:
        _api_path_cache.pop(base_path, None)


class _MissSentinel:
    pass


_MISS = _MissSentinel()


class APIService:
    """Service for managing generated APIs"""

    @staticmethod
    def get_table_metadata(
        connection_id: int,
        user_id: int,
        schema: str,
        table: str
    ) -> Optional[Dict[str, Any]]:
        """
        Get detailed metadata about a table.
        Delegates to the appropriate driver for DB-specific column extraction.

        Args:
            connection_id: Database connection ID
            user_id: User ID
            schema: Schema name
            table: Table name

        Returns:
            Dictionary with table metadata or None
        """
        connection = ConnectionService.get_connection_by_id(connection_id, user_id)
        if not connection:
            return None

        driver = get_driver(connection["db_type"])
        return driver.get_columns(
            connection["host"],
            connection["port"],
            connection["default_database"],
            connection["username"],
            connection["password"],
            schema,
            table
        )
    
    @staticmethod
    def generate_api_name(table_name: str) -> str:
        """
        Generate a friendly API name from table name
        
        Args:
            table_name: Database table name (e.g., 'user_accounts')
            
        Returns:
            Friendly API name (e.g., 'User Accounts API')
        """
        # Replace underscores with spaces
        name = table_name.replace("_", " ")
        
        # Capitalize each word
        name = " ".join(word.capitalize() for word in name.split())
        
        # Add "API" suffix
        return f"{name} API"
    
    @staticmethod
    def generate_base_path(table_name: str, username: str = None, version: int = 1) -> str:
        """
        Generate a versioned base path from table name.
        Includes username namespace and version suffix to prevent collisions.

        Args:
            table_name: Database table name (e.g., 'user_accounts')
            username: Owner's username for namespacing (e.g., 'alice')
            version: API version number (e.g., 1 → '/api/alice/user-accounts/v1')

        Returns:
            Namespaced versioned base path (e.g., '/api/alice/user-accounts/v1')
        """
        path = table_name.lower().replace("_", "-")
        if username:
            slug = username.lower().replace(" ", "-")
            return f"/api/{slug}/{path}/v{version}"
        return f"/api/{path}/v{version}"

    @staticmethod
    def get_next_version(
        user_id: int,
        connection_id: int,
        schema_name: str,
        table_name: str,
    ) -> int:
        """
        Return the next available version number for a given user+table combination.
        If the user has no existing API for this table, returns 1.

        Args:
            user_id: User ID
            connection_id: Database connection ID
            schema_name: Schema name
            table_name: Table name

        Returns:
            Next version integer (existing_max + 1, or 1 if none exist)
        """
        with user_scoped_transaction(user_id) as conn:
            result = conn.execute(
                text("""
                    SELECT COALESCE(MAX(version), 0) + 1
                    FROM generated_apis
                    WHERE user_id       = :user_id
                    AND   connection_id = :connection_id
                    AND   schema_name   = :schema_name
                    AND   table_name    = :table_name
                """),
                {
                    "user_id":       user_id,
                    "connection_id": connection_id,
                    "schema_name":   schema_name,
                    "table_name":    table_name,
                }
            ).scalar()
            return result or 1

    @staticmethod
    def check_api_exists(user_id: int, base_path: str) -> bool:
        """
        Check if an API with this base path already exists globally.
        Paths must be globally unique — two users cannot share the same path
        because the proxy resolves paths without user context.

        Args:
            user_id: Unused — kept for API compatibility
            base_path: API base path

        Returns:
            True if exists, False otherwise
        """
        engine = get_platform_engine()

        with engine.connect() as conn:
            result = conn.execute(
                text("SELECT id FROM generated_apis WHERE base_path = :base_path"),
                {"base_path": base_path}
            ).fetchone()

            return result is not None
    
    @staticmethod
    def create_api(
        user_id: int,
        connection_id: int,
        api_name: str,
        schema_name: str,
        table_name: str,
        base_path: str,
        enabled_methods: List[str],
        auth_type: str = "none",
        allowed_columns: Optional[List[str]] = None,
        default_format: str = "json",
        version: int = 1,
        graphql_enabled: bool = False,
        column_aliases: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Create a new generated API
        
        Args:
            user_id: User ID
            connection_id: Database connection ID
            api_name: Friendly API name
            schema_name: Database schema
            table_name: Database table
            base_path: API base path
            enabled_methods: List of enabled HTTP methods
            auth_type: Authentication type (none, api_key, jwt)
            
        Returns:
            Dictionary with created API info
            
        Raises:
            ValueError: If API with base path already exists
        """
        # check_api_exists is a GLOBAL uniqueness check (paths must be unique
        # across all users since the proxy resolves them without user context).
        # It deliberately stays on the platform/bypass engine.
        if APIService.check_api_exists(user_id, base_path):
            raise ValueError(f"API with base path '{base_path}' already exists")

        with user_scoped_transaction(user_id) as conn:
            # column_aliases is JSONB — psycopg2 serializes a Python dict directly.
            # An empty dict {} is treated as "no aliases" (same as None) downstream.
            aliases_to_persist = column_aliases if column_aliases else None
            if aliases_to_persist is not None:
                import json as _json
                aliases_to_persist = _json.dumps(aliases_to_persist)

            query = text("""
                INSERT INTO generated_apis (
                    user_id, connection_id, api_name, schema_name,
                    table_name, base_path, version, enabled_methods, auth_type,
                    allowed_columns, column_aliases, default_format, graphql_enabled,
                    is_active, created_at, updated_at
                )
                VALUES (
                    :user_id, :connection_id, :api_name, :schema_name,
                    :table_name, :base_path, :version, :enabled_methods, :auth_type,
                    :allowed_columns, CAST(:column_aliases AS JSONB), :default_format, :graphql_enabled,
                    true, NOW(), NOW()
                )
                RETURNING id, api_name, base_path, created_at, version
            """)

            result = conn.execute(
                query,
                {
                    "user_id":         user_id,
                    "connection_id":   connection_id,
                    "api_name":        api_name,
                    "schema_name":     schema_name,
                    "table_name":      table_name,
                    "base_path":       base_path,
                    "version":         version,
                    "enabled_methods": enabled_methods,
                    "auth_type":       auth_type,
                    "allowed_columns": allowed_columns,
                    "column_aliases":  aliases_to_persist,
                    "default_format":  default_format if default_format in ("json", "csv", "parquet") else "json",
                    "graphql_enabled": graphql_enabled,
                }
            ).fetchone()

            return {
                "id":              result[0],
                "api_name":        result[1],
                "base_path":       result[2],
                "created_at":      result[3],
                "version":         result[4],
                "enabled_methods": enabled_methods,
                "graphql_enabled": graphql_enabled,
            }
    
    @staticmethod
    def get_user_apis(user_id: int) -> List[Dict[str, Any]]:
        """
        Get all APIs for a user
        
        Args:
            user_id: User ID
            
        Returns:
            List of API dictionaries
        """
        with user_scoped_transaction(user_id) as conn:
            query = text("""
                SELECT
                    ga.id,
                    ga.api_name,
                    ga.schema_name,
                    ga.table_name,
                    ga.base_path,
                    ga.enabled_methods,
                    ga.auth_type,
                    ga.is_active,
                    ga.created_at,
                    udc.connection_name,
                    udc.db_type,
                    ga.allowed_columns,
                    ga.is_read_only,
                    ga.version,
                    ga.deprecated_at,
                    ga.column_aliases
                FROM generated_apis ga
                JOIN user_database_connections udc ON ga.connection_id = udc.id
                WHERE ga.user_id = :user_id
                ORDER BY ga.created_at DESC
            """)

            results = conn.execute(query, {"user_id": user_id}).fetchall()

            apis = []
            for row in results:
                apis.append({
                    "id":              row[0],
                    "api_name":        row[1],
                    "schema_name":     row[2],
                    "table_name":      row[3],
                    "base_path":       row[4],
                    "enabled_methods": row[5],
                    "auth_type":       row[6],
                    "is_active":       row[7],
                    "created_at":      row[8],
                    "connection_name": row[9],
                    "db_type":         row[10],
                    "allowed_columns": row[11],
                    "is_read_only":    bool(row[12]) if row[12] is not None else False,
                    "version":         row[13] if row[13] is not None else 1,
                    "deprecated_at":   row[14],
                    "column_aliases":  row[15] or {},
                })

            return apis
    
    @staticmethod
    def get_api_by_id(api_id: int, user_id: int) -> Optional[Dict[str, Any]]:
        """
        Get a single API by ID
        
        Args:
            api_id: API ID
            user_id: User ID (for security check)
            
        Returns:
            API dictionary or None
        """
        with user_scoped_transaction(user_id) as conn:
            query = text("""
                SELECT
                    ga.id,
                    ga.connection_id,
                    ga.api_name,
                    ga.schema_name,
                    ga.table_name,
                    ga.base_path,
                    ga.enabled_methods,
                    ga.auth_type,
                    ga.is_active,
                    ga.created_at,
                    udc.connection_name,
                    ga.version,
                    ga.graphql_enabled,
                    ga.allowed_columns,
                    ga.column_aliases,
                    ga.default_format
                FROM generated_apis ga
                JOIN user_database_connections udc ON ga.connection_id = udc.id
                WHERE ga.id = :api_id AND ga.user_id = :user_id
            """)

            result = conn.execute(
                query,
                {"api_id": api_id, "user_id": user_id}
            ).fetchone()

            if not result:
                return None

            return {
                "id":              result[0],
                "connection_id":   result[1],
                "api_name":        result[2],
                "schema_name":     result[3],
                "table_name":      result[4],
                "base_path":       result[5],
                "enabled_methods": result[6],
                "auth_type":       result[7],
                "is_active":       result[8],
                "created_at":      result[9],
                "connection_name": result[10],
                "version":         result[11] if result[11] is not None else 1,
                "default_format":  result[15] or "json",
                "graphql_enabled": bool(result[12]) if result[12] is not None else False,
                "allowed_columns": result[13],
                "column_aliases":  result[14] or {},
            }
    
    @staticmethod
    def toggle_api_status(api_id: int, user_id: int) -> Optional[bool]:
        """
        Toggle an API's active status.

        Returns:
            The new is_active value, or None if not found.
        """
        with user_scoped_transaction(user_id) as conn:
            # Fetch base_path first so we can invalidate the cache
            row = conn.execute(
                text("SELECT base_path FROM generated_apis WHERE id = :api_id AND user_id = :user_id"),
                {"api_id": api_id, "user_id": user_id}
            ).fetchone()
            if not row:
                return None

            base_path = row[0]

            result = conn.execute(
                text("""
                    UPDATE generated_apis
                    SET is_active = NOT is_active, updated_at = NOW()
                    WHERE id = :api_id AND user_id = :user_id
                    RETURNING is_active
                """),
                {"api_id": api_id, "user_id": user_id}
            ).fetchone()

        _cache_invalidate(base_path)
        return result[0] if result else None

    @staticmethod
    def toggle_read_only(api_id: int, user_id: int) -> Optional[bool]:
        """
        Toggle an API's read-only flag.

        Returns:
            The new is_read_only value, or None if not found.
        """
        with user_scoped_transaction(user_id) as conn:
            row = conn.execute(
                text("SELECT base_path FROM generated_apis WHERE id = :api_id AND user_id = :user_id"),
                {"api_id": api_id, "user_id": user_id}
            ).fetchone()
            if not row:
                return None

            base_path = row[0]

            result = conn.execute(
                text("""
                    UPDATE generated_apis
                    SET is_read_only = NOT is_read_only, updated_at = NOW()
                    WHERE id = :api_id AND user_id = :user_id
                    RETURNING is_read_only
                """),
                {"api_id": api_id, "user_id": user_id}
            ).fetchone()

        _cache_invalidate(base_path)
        return result[0] if result else None

    @staticmethod
    def delete_api(api_id: int, user_id: int) -> bool:
        """
        Permanently delete an API. Logs in api_logs are preserved.

        Args:
            api_id: API ID
            user_id: User ID (for security check)

        Returns:
            True if deleted successfully
        """
        engine = get_platform_engine()

        with engine.begin() as conn:
            # Fetch base_path before deleting so we can invalidate the cache
            row = conn.execute(
                text("SELECT base_path FROM generated_apis WHERE id = :api_id AND user_id = :user_id"),
                {"api_id": api_id, "user_id": user_id}
            ).fetchone()

            if not row:
                return False

            base_path = row[0]

            result = conn.execute(
                text("DELETE FROM generated_apis WHERE id = :api_id AND user_id = :user_id"),
                {"api_id": api_id, "user_id": user_id}
            )

        if result.rowcount > 0:
            _cache_invalidate(base_path)
            return True
        return False

    @staticmethod
    def get_user_api_stats(user_id: int) -> Dict[int, Dict]:
        """
        Return 30-day request stats for every API owned by this user.

        Returns a dict keyed by api_id:
          {
            api_id: {
              "total_requests": int,
              "error_count":    int,
              "avg_response_ms": int | None,
              "last_called":     datetime | None,
            }
          }

        Returns an empty dict (not an exception) when api_logs has no data yet.
        """
        try:
            with user_scoped_transaction(user_id) as conn:
                rows = conn.execute(
                    text("""
                        SELECT
                            api_id,
                            COUNT(*)                                            AS total_requests,
                            COUNT(*) FILTER (WHERE status_code >= 400)         AS error_count,
                            ROUND(AVG(response_time_ms))::int                  AS avg_response_ms,
                            MAX(timestamp)                                      AS last_called
                        FROM api_logs
                        WHERE user_id   = :user_id
                        AND   timestamp >= NOW() - INTERVAL '30 days'
                        GROUP BY api_id
                    """),
                    {"user_id": user_id},
                ).fetchall()

            return {
                row[0]: {
                    "total_requests":  row[1],
                    "error_count":     row[2],
                    "avg_response_ms": row[3],
                    "last_called":     row[4],
                }
                for row in rows
            }
        except Exception as e:
            print(f"⚠️  get_user_api_stats failed: {e}")
            return {}

    @staticmethod
    def get_api_by_base_path(base_path: str) -> Optional[Dict[str, Any]]:
        """
        Look up a generated API by its base_path (for proxy routing).
        Results are cached in-process for _API_CACHE_TTL seconds to avoid
        a platform DB round-trip + Fernet decrypt on every proxy request.
        """
        cached = _cache_get(base_path)
        if not isinstance(cached, _MissSentinel):
            return cached  # may be None (known-404) or a dict

        engine = get_platform_engine()

        with engine.connect() as conn:
            query = text("""
                SELECT
                    ga.id,
                    ga.user_id,
                    ga.connection_id,
                    ga.api_name,
                    ga.schema_name,
                    ga.table_name,
                    ga.base_path,
                    ga.enabled_methods,
                    ga.auth_type,
                    udc.host,
                    udc.port,
                    udc.username,
                    udc.encrypted_password,
                    udc.default_database,
                    udc.db_type,
                    ga.allowed_columns,
                    ga.default_format,
                    ga.is_read_only,
                    ga.deprecated_at,
                    ga.column_aliases
                FROM generated_apis ga
                JOIN user_database_connections udc ON ga.connection_id = udc.id
                WHERE ga.base_path = :base_path
                AND ga.is_active = true
                AND udc.is_active = true
            """)

            result = conn.execute(query, {"base_path": base_path}).fetchone()

            if not result:
                _cache_set(base_path, None)  # cache the miss to avoid repeated DB hits
                return None

            # Decrypt password
            from app.core.security import decrypt_string
            try:
                password = decrypt_string(result[12])
            except Exception:
                return None

            api_config = {
                "id": result[0],
                "user_id": result[1],
                "connection_id": result[2],
                "api_name": result[3],
                "schema_name": result[4],
                "table_name": result[5],
                "base_path": result[6],
                "enabled_methods": result[7],
                "auth_type": result[8],
                "host": result[9],
                "port": result[10],
                "username": result[11],
                "password": password,
                "default_database": result[13],
                "db_type": result[14],
                "allowed_columns": result[15],
                "default_format": result[16] or "json",
                "is_read_only":   bool(result[17]) if result[17] is not None else False,
                "deprecated_at":  result[18],
                "column_aliases": result[19] or {},
            }
            _cache_set(base_path, api_config)
            return api_config

    @staticmethod
    def deprecate_older_versions(
        user_id: int, connection_id: int, schema_name: str, table_name: str, current_version: int
    ) -> int:
        """
        Mark all versions < current_version for this user+table as deprecated.
        Called automatically when a new version is published.
        Returns count of rows updated.
        """
        with user_scoped_transaction(user_id) as conn:
            result = conn.execute(
                text("""
                    UPDATE generated_apis
                    SET deprecated_at = NOW()
                    WHERE user_id       = :user_id
                    AND   connection_id = :connection_id
                    AND   schema_name   = :schema_name
                    AND   table_name    = :table_name
                    AND   version       < :current_version
                    AND   deprecated_at IS NULL
                """),
                {
                    "user_id":         user_id,
                    "connection_id":   connection_id,
                    "schema_name":     schema_name,
                    "table_name":      table_name,
                    "current_version": current_version,
                },
            )
            return result.rowcount

    @staticmethod
    def toggle_deprecated(api_id: int, user_id: int) -> Optional[bool]:
        """
        Toggle the deprecated_at flag for an API.
        Returns new deprecated state (True/False) or None if not found.
        """
        with user_scoped_transaction(user_id) as conn:
            row = conn.execute(
                text("SELECT deprecated_at FROM generated_apis WHERE id = :id AND user_id = :uid"),
                {"id": api_id, "uid": user_id},
            ).fetchone()
            if not row:
                return None
            if row[0] is None:
                conn.execute(
                    text("UPDATE generated_apis SET deprecated_at = NOW() WHERE id = :id AND user_id = :uid"),
                    {"id": api_id, "uid": user_id},
                )
                return True
            else:
                conn.execute(
                    text("UPDATE generated_apis SET deprecated_at = NULL WHERE id = :id AND user_id = :uid"),
                    {"id": api_id, "uid": user_id},
                )
                return False

    @staticmethod
    def invalidate_api_cache(base_path: str):
        """Evict a cached API config immediately (call on delete/toggle/update)."""
        _cache_invalidate(base_path)

    @staticmethod
    def get_active_apis_by_username(username: str) -> List[Dict[str, Any]]:
        """
        Return full API configs (including decrypted credentials) for all active
        APIs belonging to *username*.  Used by the GraphQL proxy to build per-user
        schemas.  Results leverage the existing get_api_by_base_path cache so
        repeated calls within the TTL window are free.
        """
        engine = get_platform_engine()

        with engine.connect() as conn:
            # 1. Resolve username → user_id
            user_row = conn.execute(
                text("SELECT id FROM users WHERE username = :username"),
                {"username": username.lower()},
            ).fetchone()
            if not user_row:
                return []

            user_id = user_row[0]

            # 2. Get base_paths for GraphQL-enabled active APIs only
            rows = conn.execute(
                text("""
                    SELECT ga.base_path
                    FROM   generated_apis ga
                    JOIN   user_database_connections udc ON ga.connection_id = udc.id
                    WHERE  ga.user_id         = :user_id
                    AND    ga.is_active        = true
                    AND    ga.graphql_enabled  = true
                    AND    udc.is_active       = true
                    ORDER  BY ga.created_at DESC
                """),
                {"user_id": user_id},
            ).fetchall()

        # 3. Reuse cached get_api_by_base_path for full credentials
        apis = []
        for (base_path,) in rows:
            api = APIService.get_api_by_base_path(base_path)
            if api:
                apis.append(api)
        return apis