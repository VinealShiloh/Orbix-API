# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Connection Service
Business logic for database connection management
Delegates DB-specific logic to app.drivers
"""

import json

from sqlalchemy import text
from typing import Optional, List, Dict, Any
from app.core.engine import (
    user_scoped_transaction,
    evict_user_engine,
)
from app.core.security import encrypt_string, decrypt_string
from app.core.ssrf_guard import check_db_host
from app.drivers import get_driver, build_database_types_dict


class ConnectionService:
    """Database connection management service - Multi-database support"""

    @staticmethod
    def get_supported_databases() -> Dict[str, Dict[str, Any]]:
        """Get list of supported database types"""
        return build_database_types_dict()

    @staticmethod
    def _read_role_privileges(
        db_type: str, host: str, port: int, database: str,
        username: str, password: str
    ) -> Optional[str]:
        """
        Ask the driver what the connecting role may do, as JSON for storage.

        Reporting only — the result never gates a connection. Returns None if
        the driver cannot answer, which the UI shows as "not checked" rather
        than as "read-only"; claiming read-only on a failed read would be the
        same false reassurance this column exists to remove.
        """
        try:
            driver = get_driver(db_type)
            result = driver.get_role_privileges(host, port, database, username, password)
            if not result or not result.get("supported"):
                return None
            return json.dumps(result)
        except Exception as e:
            print(f"⚠️  privilege read failed for {db_type} at {host}: {e}")
            return None

    @staticmethod
    def test_connection_by_type(
        db_type: str,
        host: str,
        port: int,
        database: str,
        username: str,
        password: str,
        trusted: bool = False,
    ) -> tuple[bool, str]:
        """Test connection based on database type.

        SSRF guard runs first for user-supplied hosts so a blocked host
        never even opens a socket. Set `trusted=True` for callers acting
        on an already-persisted row (its host was gated at add/update
        time) or for operator-managed rows like the auto-attached Demo DB.
        """
        if not trusted:
            try:
                check_db_host(host)
            except ValueError as e:
                return False, str(e)
        try:
            driver = get_driver(db_type)
            return driver.test_connection(host, port, database, username, password)
        except ValueError:
            return False, f"Unsupported database type: {db_type}"

    @staticmethod
    def create_connection(
        user_id: int,
        connection_name: str,
        host: str,
        port: int,
        username: str,
        password: str,
        default_database: str,
        db_type: str = "postgresql",
        skip_test: bool = False,
        is_demo: bool = False,
    ) -> Dict:
        """Create a new database connection.

        is_demo=True marks the row as the auto-attached demo. Demo rows
        are hidden from the edit UI, and update_connection() refuses
        changes to them.

        SSRF guard: user-supplied hosts must not resolve to private ranges.
        Demo DB auto-attach (is_demo=True) is exempt — those rows come from
        DEMO_DB_* env vars set by the operator, not from a web request, and
        the shipped demo is `db`, the compose service next door. The exemption
        is what lets the demo work without turning the guard off globally.
        """
        if not is_demo:
            try:
                check_db_host(host)
            except ValueError as e:
                raise ValueError(str(e))
        with user_scoped_transaction(user_id) as conn:
            result = conn.execute(
                text("""
                    SELECT id FROM user_database_connections
                    WHERE user_id = :user_id AND connection_name = :name
                """),
                {"user_id": user_id, "name": connection_name}
            ).fetchone()

            if result:
                raise ValueError(f"Connection '{connection_name}' already exists")

            if not skip_test:
                success, message = ConnectionService.test_connection_by_type(
                    db_type, host, port, default_database, username, password
                )
                if not success:
                    raise ValueError(f"Connection test failed: {message}")

            encrypted_password = encrypt_string(password)

            result = conn.execute(
                text("""
                    INSERT INTO user_database_connections (
                        user_id, connection_name, db_type, host, port, username,
                        encrypted_password, default_database, is_active,
                        is_demo, last_connected_at, last_connection_status,
                        role_privileges, role_privileges_checked_at
                    )
                    VALUES (
                        :user_id, :name, :db_type, :host, :port, :username,
                        :password, :database, true,
                        :is_demo, NOW(), 'connected',
                        CAST(:privileges AS JSONB),
                        CASE WHEN :privileges IS NULL THEN NULL ELSE NOW() END
                    )
                    RETURNING id, connection_name, host, port, created_at
                """),
                {
                    "user_id": user_id,
                    "name": connection_name,
                    "db_type": db_type,
                    "host": host,
                    "port": port,
                    "username": username,
                    "password": encrypted_password,
                    "database": default_database,
                    "is_demo": is_demo,
                    "privileges": ConnectionService._read_role_privileges(
                        db_type, host, port, default_database, username, password
                    ),
                }
            ).fetchone()

            return {
                "id": result[0],
                "connection_name": result[1],
                "host": result[2],
                "port": result[3],
                "created_at": result[4]
            }

    @staticmethod
    def get_user_connections(user_id: int) -> List[Dict]:
        """Get all connections for a user"""
        with user_scoped_transaction(user_id) as conn:
            results = conn.execute(
                text("""
                    SELECT
                        id, connection_name, db_type, host, port, username,
                        default_database, is_active, last_connected_at,
                        last_connection_status, connection_test_count,
                        created_at, updated_at, is_demo,
                        role_privileges, role_privileges_checked_at
                    FROM user_database_connections
                    WHERE user_id = :user_id
                    ORDER BY created_at DESC
                """),
                {"user_id": user_id}
            ).fetchall()

            connections = []
            for row in results:
                db_type = row[2] or "postgresql"
                try:
                    db_config = get_driver(db_type).to_config_dict()
                except ValueError:
                    db_config = get_driver("postgresql").to_config_dict()

                connections.append({
                    "id": row[0],
                    "connection_name": row[1],
                    "db_type": db_type,
                    "db_type_name": db_config["name"],
                    "db_type_icon": db_config["icon"],
                    "host": row[3],
                    "port": row[4],
                    "username": row[5],
                    "default_database": row[6],
                    "is_active": row[7],
                    "last_connected_at": row[8],
                    "last_connection_status": row[9],
                    "connection_test_count": row[10],
                    "created_at": row[11],
                    "updated_at": row[12],
                    "is_demo": bool(row[13]),
                    "role_privileges": row[14],
                    "role_privileges_checked_at": row[15],
                })

            return connections

    @staticmethod
    def get_connection_by_id(connection_id: int, user_id: int) -> Optional[Dict]:
        """Get a single connection by ID with decrypted password"""
        with user_scoped_transaction(user_id) as conn:
            result = conn.execute(
                text("""
                    SELECT
                        id, connection_name, db_type, host, port, username,
                        encrypted_password, default_database, is_active,
                        last_connected_at, last_connection_status,
                        created_at, is_demo,
                        role_privileges, role_privileges_checked_at
                    FROM user_database_connections
                    WHERE id = :conn_id AND user_id = :user_id
                """),
                {"conn_id": connection_id, "user_id": user_id}
            ).fetchone()

            if not result:
                return None

            decrypted_password = decrypt_string(result[6])
            db_type = result[2] or "postgresql"
            try:
                db_config = get_driver(db_type).to_config_dict()
            except ValueError:
                db_config = get_driver("postgresql").to_config_dict()

            return {
                "id": result[0],
                "connection_name": result[1],
                "db_type": db_type,
                "db_type_name": db_config["name"],
                "db_type_icon": db_config["icon"],
                "host": result[3],
                "port": result[4],
                "username": result[5],
                "password": decrypted_password,
                "default_database": result[7],
                "is_active": result[8],
                "last_connected_at": result[9],
                "last_connection_status": result[10],
                "created_at": result[11],
                "is_demo": bool(result[12]),
                "role_privileges": result[13],
                "role_privileges_checked_at": result[14],
            }

    @staticmethod
    def update_connection(
        connection_id: int,
        user_id: int,
        connection_name: Optional[str] = None,
        host: Optional[str] = None,
        port: Optional[int] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        default_database: Optional[str] = None
    ) -> bool:
        """Update a connection"""
        existing = ConnectionService.get_connection_by_id(connection_id, user_id)
        if not existing:
            raise ValueError("Connection not found")

        # The auto-attached Demo DB is operator-managed (creds come from
        # DEMO_DB_* env vars). Users cannot rebrand or repoint it — they
        # can delete it via delete_connection() if they want it gone.
        if existing.get("is_demo"):
            raise ValueError("The Demo Database connection cannot be edited")

        # SSRF guard: only re-check when host actually changes, so we
        # don't reject rows whose original host was inserted before this
        # guard existed (or via a legitimate operator path).
        if host is not None and host != existing["host"]:
            try:
                check_db_host(host)
            except ValueError as e:
                raise ValueError(str(e))

        final_name = connection_name or existing["connection_name"]
        final_host = host or existing["host"]
        final_port = port or existing["port"]
        final_username = username or existing["username"]
        final_password = password or existing["password"]
        final_database = default_database or existing["default_database"]

        # Connection test is NOT run here — save always succeeds.
        # Use the dedicated /test endpoint (TEST button) to verify reachability.
        # Reason: internal hostnames (e.g. a PaaS private network) are not
        # resolvable from the developer's local machine, causing false 400s.

        with user_scoped_transaction(user_id) as conn:
            if password:
                encrypted_password = encrypt_string(password)
            else:
                # Pull the existing encrypted blob inside the same transaction.
                # RLS still applies — only the caller's own row is visible.
                row = conn.execute(
                    text("SELECT encrypted_password FROM user_database_connections WHERE id = :id"),
                    {"id": connection_id}
                ).fetchone()
                if not row:
                    raise ValueError("Connection not found")
                encrypted_password = row[0]

            conn.execute(
                text("""
                    UPDATE user_database_connections
                    SET connection_name = :name,
                        host = :host,
                        port = :port,
                        username = :username,
                        encrypted_password = :password,
                        default_database = :database,
                        last_connected_at = NOW(),
                        last_connection_status = 'connected',
                        updated_at = NOW()
                    WHERE id = :conn_id AND user_id = :user_id
                """),
                {
                    "conn_id": connection_id,
                    "user_id": user_id,
                    "name": final_name,
                    "host": final_host,
                    "port": final_port,
                    "username": final_username,
                    "password": encrypted_password,
                    "database": final_database
                }
            )

        # Evict stale cached engine so the next request rebuilds with new creds
        try:
            evict_user_engine(final_host, final_port, final_database, final_username, final_password, existing["db_type"])
        except Exception:
            pass

        return True

    @staticmethod
    def delete_connection(connection_id: int, user_id: int) -> bool:
        """Delete a connection and its cached metadata"""
        with user_scoped_transaction(user_id) as conn:
            # Clean up cached metadata first (RLS already scopes by user_id)
            conn.execute(
                text("DELETE FROM table_metadata_cache WHERE connection_id = :cid"),
                {"cid": connection_id}
            )

            result = conn.execute(
                text("""
                    DELETE FROM user_database_connections
                    WHERE id = :conn_id AND user_id = :user_id
                """),
                {"conn_id": connection_id, "user_id": user_id}
            )

            return result.rowcount > 0

    @staticmethod
    def test_connection_health(connection_id: int, user_id: int) -> tuple[bool, str]:
        """Test if a connection is still working"""
        connection = ConnectionService.get_connection_by_id(connection_id, user_id)
        if not connection:
            return False, "Connection not found"

        success, message = ConnectionService.test_connection_by_type(
            connection["db_type"],
            connection["host"],
            connection["port"],
            connection["default_database"],
            connection["username"],
            connection["password"],
            trusted=True,  # already-persisted row: gated at add/update time
        )

        # Only ask about privileges when the connection actually opened; a
        # failed test leaves the previous answer in place rather than wiping it.
        privileges = None
        if success:
            privileges = ConnectionService._read_role_privileges(
                connection["db_type"], connection["host"], connection["port"],
                connection["default_database"], connection["username"],
                connection["password"],
            )

        with user_scoped_transaction(user_id) as conn:
            status = "connected" if success else "failed"
            conn.execute(
                text("""
                    UPDATE user_database_connections
                    SET last_connected_at = NOW(),
                        last_connection_status = :status,
                        last_error_message = :message,
                        connection_test_count = connection_test_count + 1,
                        role_privileges = COALESCE(
                            CAST(:privileges AS JSONB), role_privileges),
                        role_privileges_checked_at = CASE
                            WHEN :privileges IS NULL THEN role_privileges_checked_at
                            ELSE NOW() END
                    WHERE id = :conn_id
                """),
                {
                    "conn_id": connection_id,
                    "status": status,
                    "message": message if not success else None,
                    "privileges": privileges,
                }
            )

        return success, message

    @staticmethod
    def get_connection_schemas(connection_id: int, user_id: int) -> List[str]:
        """Get list of schemas for a database connection"""
        connection = ConnectionService.get_connection_by_id(connection_id, user_id)
        if not connection:
            return []
        try:
            driver = get_driver(connection.get("db_type", "postgresql"))
            return driver.get_schemas(
                connection["host"], connection["port"],
                connection["default_database"],
                connection["username"], connection["password"]
            )
        except Exception as e:
            print(f"Error fetching schemas: {e}")
            return []

    @staticmethod
    def get_schema_tables(connection_id: int, user_id: int, schema_name: str) -> List[Dict]:
        """Get list of tables within a schema"""
        connection = ConnectionService.get_connection_by_id(connection_id, user_id)
        if not connection:
            return []
        try:
            driver = get_driver(connection.get("db_type", "postgresql"))
            return driver.get_tables(
                connection["host"], connection["port"],
                connection["default_database"],
                connection["username"], connection["password"],
                schema_name
            )
        except Exception as e:
            print(f"Error fetching tables: {e}")
            return []
