"""
OrbixAPI - ETL Service
Scans user database tables and caches metadata snapshots.
"""

import json
from sqlalchemy import text
from typing import Optional, List, Dict, Any
from app.core.engine import get_platform_engine
from app.services.connection_service import ConnectionService
from app.drivers import get_driver


class ETLService:
    """Service for scanning and caching table metadata from user databases."""

    @staticmethod
    def scan_table(
        connection_id: int,
        user_id: int,
        schema_name: str,
        table_name: str,
    ) -> Optional[Dict[str, Any]]:
        """
        Scan a single table and cache its metadata.
        Uses UPSERT to update existing entries.

        Returns:
            Cached metadata dict, or None on failure.
        """
        connection = ConnectionService.get_connection_by_id(connection_id, user_id)
        if not connection:
            return None

        driver = get_driver(connection["db_type"])
        host = connection["host"]
        port = connection["port"]
        database = connection["default_database"]
        username = connection["username"]
        password = connection["password"]

        # Gather metadata from driver
        columns_data = driver.get_columns(host, port, database, username, password, schema_name, table_name)
        size_data = driver.get_table_size(host, port, database, username, password, schema_name, table_name)

        indexes_data = []
        fk_data = []
        if hasattr(driver, 'get_indexes'):
            indexes_data = driver.get_indexes(host, port, database, username, password, schema_name, table_name)
        if hasattr(driver, 'get_foreign_keys'):
            fk_data = driver.get_foreign_keys(host, port, database, username, password, schema_name, table_name)

        # Build cache entry
        columns_list = columns_data.get("columns", []) if columns_data else []
        primary_key = columns_data.get("primary_key", []) if columns_data else []
        row_count = columns_data.get("row_count") if columns_data else None

        entry = {
            "connection_id": connection_id,
            "user_id": user_id,
            "schema_name": schema_name,
            "table_name": table_name,
            "column_count": len(columns_list),
            "row_count": row_count,
            "size_bytes": size_data.get("size_bytes"),
            "size_formatted": size_data.get("size_formatted", "Unknown"),
            "index_count": len(indexes_data),
            "fk_count": len(fk_data),
            "primary_key": primary_key or None,
            "columns": json.dumps(columns_list),
            "indexes": json.dumps(indexes_data),
            "foreign_keys": json.dumps(fk_data),
        }

        # UPSERT into platform DB
        engine = get_platform_engine()
        try:
            with engine.begin() as conn:
                conn.execute(
                    text("""
                        INSERT INTO table_metadata_cache
                            (connection_id, user_id, schema_name, table_name,
                             column_count, row_count, size_bytes, size_formatted,
                             index_count, fk_count, primary_key,
                             columns, indexes, foreign_keys, scanned_at)
                        VALUES
                            (:connection_id, :user_id, :schema_name, :table_name,
                             :column_count, :row_count, :size_bytes, :size_formatted,
                             :index_count, :fk_count, :primary_key,
                             CAST(:columns AS jsonb), CAST(:indexes AS jsonb), CAST(:foreign_keys AS jsonb), NOW())
                        ON CONFLICT (connection_id, schema_name, table_name)
                        DO UPDATE SET
                            column_count = EXCLUDED.column_count,
                            row_count = EXCLUDED.row_count,
                            size_bytes = EXCLUDED.size_bytes,
                            size_formatted = EXCLUDED.size_formatted,
                            index_count = EXCLUDED.index_count,
                            fk_count = EXCLUDED.fk_count,
                            primary_key = EXCLUDED.primary_key,
                            columns = EXCLUDED.columns,
                            indexes = EXCLUDED.indexes,
                            foreign_keys = EXCLUDED.foreign_keys,
                            scanned_at = NOW()
                    """),
                    entry,
                )
        except Exception as e:
            print(f"[ETL] Error caching metadata for {schema_name}.{table_name}: {e}")
            return None

        entry["columns"] = columns_list
        entry["indexes"] = indexes_data
        entry["foreign_keys"] = fk_data
        return entry

    @staticmethod
    def get_cached_metadata(
        connection_id: int,
        schema_name: str,
        table_name: str,
    ) -> Optional[Dict[str, Any]]:
        """Retrieve cached metadata for a table."""
        engine = get_platform_engine()
        with engine.connect() as conn:
            result = conn.execute(
                text("""
                    SELECT
                        column_count, row_count, size_bytes, size_formatted,
                        index_count, fk_count, primary_key,
                        columns, indexes, foreign_keys, scanned_at
                    FROM table_metadata_cache
                    WHERE connection_id = :connection_id
                    AND schema_name = :schema_name
                    AND table_name = :table_name
                """),
                {"connection_id": connection_id, "schema_name": schema_name, "table_name": table_name},
            ).fetchone()

            if not result:
                return None

            return {
                "column_count": result[0],
                "row_count": result[1],
                "size_bytes": result[2],
                "size_formatted": result[3],
                "index_count": result[4],
                "fk_count": result[5],
                "primary_key": result[6],
                "columns": result[7],
                "indexes": result[8],
                "foreign_keys": result[9],
                "scanned_at": result[10].isoformat() if result[10] else None,
            }

    @staticmethod
    def get_user_metadata_summary(user_id: int) -> List[Dict[str, Any]]:
        """Get metadata summary for all cached tables of a user (for admin dashboard)."""
        engine = get_platform_engine()
        with engine.connect() as conn:
            results = conn.execute(
                text("""
                    SELECT
                        tmc.id, tmc.connection_id, tmc.schema_name, tmc.table_name,
                        tmc.column_count, tmc.row_count, tmc.size_formatted,
                        tmc.index_count, tmc.fk_count, tmc.scanned_at,
                        udc.connection_name, udc.db_type
                    FROM table_metadata_cache tmc
                    JOIN user_database_connections udc ON tmc.connection_id = udc.id
                    WHERE tmc.user_id = :user_id
                    ORDER BY tmc.scanned_at DESC
                """),
                {"user_id": user_id},
            ).fetchall()

            return [
                {
                    "id": r[0],
                    "connection_id": r[1],
                    "schema_name": r[2],
                    "table_name": r[3],
                    "column_count": r[4],
                    "row_count": r[5],
                    "size_formatted": r[6],
                    "index_count": r[7],
                    "fk_count": r[8],
                    "scanned_at": r[9].isoformat() if r[9] else None,
                    "connection_name": r[10],
                    "db_type": r[11],
                }
                for r in results
            ]

    @staticmethod
    def delete_connection_cache(connection_id: int) -> int:
        """Delete all cached metadata for a connection (called on connection delete)."""
        engine = get_platform_engine()
        with engine.begin() as conn:
            result = conn.execute(
                text("DELETE FROM table_metadata_cache WHERE connection_id = :cid"),
                {"cid": connection_id},
            )
            return result.rowcount
