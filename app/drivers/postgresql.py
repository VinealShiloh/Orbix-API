# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""OrbixAPI - PostgreSQL Driver"""

from app.drivers.base import SQLDriver, _format_size
from app.core.ssrf_guard import is_private_host


class PostgreSQLDriver(SQLDriver):
    name = "PostgreSQL"
    icon = "storage"
    db_type = "postgresql"
    default_port = 5432
    supports_schemas = True
    supports_api = True
    connection_string_format = "postgresql://{username}:{password}@{host}:{port}/{database}"

    def build_connection_url(self, host, port, database, username, password):
        from urllib.parse import quote_plus
        base = f"postgresql+psycopg2://{quote_plus(str(username))}:{quote_plus(str(password))}@{host}:{port}/{database}"
        # Managed Postgres services require SSL; a self-hosted one usually
        # speaks none. Decide from the address the host resolves to, not from
        # how the host is spelled — "db" and "192.168.1.50" are as local as
        # "localhost", and a cloud database never resolves to a private address.
        if not is_private_host(host):
            base += "?sslmode=require"
        return base

    def timeout_connect_args(self, seconds: int) -> dict:
        """psycopg2 passes `options` straight to the server at connect time."""
        return {"options": f"-c statement_timeout={seconds * 1000}"}

    def test_connection(self, host, port, database, username, password):
        try:
            from sqlalchemy import create_engine, text
            engine = create_engine(
                self.build_connection_url(host, port, database, username, password),
                pool_pre_ping=True,
                connect_args={"connect_timeout": 10},
            )
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            engine.dispose()
            return True, "Connection successful"
        except Exception as e:
            return False, f"Connection failed: {str(e)}"

    def get_schemas(self, host, port, database, username, password):
        from app.core.engine import get_user_database_engine
        engine = get_user_database_engine(host, port, database, username, password, db_type="postgresql")
        from sqlalchemy import text
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT schema_name FROM information_schema.schemata
                WHERE schema_name NOT IN ('pg_catalog','information_schema','pg_toast')
                ORDER BY schema_name
            """)).fetchall()
        return [row[0] for row in rows]

    def get_tables(self, host, port, database, username, password, schema):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type="postgresql")
        tables = []
        with engine.connect() as conn:
            # Fetch base tables and views from information_schema
            result = conn.execute(
                text("""
                    SELECT table_name, table_type FROM information_schema.tables
                    WHERE table_schema = :schema AND table_type IN ('BASE TABLE', 'VIEW')
                    ORDER BY table_type, table_name
                """),
                {"schema": schema}
            ).fetchall()
            for row in result:
                table_name = row[0]
                table_type = row[1]
                object_type = "table" if table_type == "BASE TABLE" else "view"
                row_count = None
                try:
                    count_result = conn.execute(
                        text(f'SELECT COUNT(*) FROM "{schema}"."{table_name}"')
                    ).fetchone()
                    row_count = count_result[0] if count_result else 0
                except Exception:
                    pass
                tables.append({"table_name": table_name, "row_count": row_count, "object_type": object_type})

            # Fetch materialized views (not in information_schema)
            mat_views = conn.execute(
                text("""
                    SELECT matviewname FROM pg_matviews
                    WHERE schemaname = :schema
                    ORDER BY matviewname
                """),
                {"schema": schema}
            ).fetchall()
            for row in mat_views:
                table_name = row[0]
                row_count = None
                try:
                    count_result = conn.execute(
                        text(f'SELECT COUNT(*) FROM "{schema}"."{table_name}"')
                    ).fetchone()
                    row_count = count_result[0] if count_result else 0
                except Exception:
                    pass
                tables.append({"table_name": table_name, "row_count": row_count, "object_type": "materialized_view"})
        return tables

    def get_columns(self, host, port, database, username, password, schema, table):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type="postgresql")
        try:
            with engine.connect() as conn:
                columns_result = conn.execute(
                    text("""
                        SELECT column_name, data_type, is_nullable, column_default
                        FROM information_schema.columns
                        WHERE table_schema = :schema AND table_name = :table
                        ORDER BY ordinal_position
                    """),
                    {"schema": schema, "table": table}
                ).fetchall()
                columns = [
                    {"name": r[0], "type": r[1], "nullable": r[2] == "YES", "default": r[3]}
                    for r in columns_result
                ]
                pk_result = conn.execute(
                    text("""
                        SELECT kcu.column_name
                        FROM information_schema.table_constraints tc
                        JOIN information_schema.key_column_usage kcu
                            ON tc.constraint_name = kcu.constraint_name
                            AND tc.table_schema = kcu.table_schema
                        WHERE tc.constraint_type = 'PRIMARY KEY'
                        AND tc.table_schema = :schema AND tc.table_name = :table
                        ORDER BY kcu.ordinal_position
                    """),
                    {"schema": schema, "table": table}
                ).fetchall()
                primary_key = [r[0] for r in pk_result]
                try:
                    count_result = conn.execute(
                        text(f'SELECT COUNT(*) FROM "{schema}"."{table}"')
                    ).fetchone()
                    row_count = count_result[0] if count_result else 0
                except Exception:
                    row_count = None
                return {
                    "columns": columns,
                    "primary_key": primary_key,
                    "row_count": row_count,
                    "column_count": len(columns)
                }
        except Exception as e:
            print(f"Error fetching table metadata: {e}")
            return None

    def quote(self, name):
        return '"' + name.replace('"', '""') + '"'

    def returning_clause(self, columns):
        if columns:
            return "RETURNING " + ", ".join(self.quote(c) for c in columns)
        return "RETURNING *"

    def build_pagination(self, limit, offset):
        return "LIMIT :limit OFFSET :offset"

    def build_insert(self, fq_table, col_list, val_list, returning):
        return f"INSERT INTO {fq_table} ({col_list}) VALUES ({val_list}) {returning}"

    def get_indexes(self, host, port, database, username, password, schema, table):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type="postgresql")
        try:
            with engine.connect() as conn:
                result = conn.execute(text("""
                    SELECT
                        i.relname AS index_name,
                        array_agg(a.attname ORDER BY array_position(ix.indkey, a.attnum)) AS columns,
                        ix.indisunique AS is_unique,
                        ix.indisprimary AS is_primary
                    FROM pg_index ix
                    JOIN pg_class t ON t.oid = ix.indrelid
                    JOIN pg_class i ON i.oid = ix.indexrelid
                    JOIN pg_namespace n ON n.oid = t.relnamespace
                    JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(ix.indkey)
                    WHERE n.nspname = :schema AND t.relname = :table
                    GROUP BY i.relname, ix.indisunique, ix.indisprimary
                    ORDER BY i.relname
                """), {"schema": schema, "table": table}).fetchall()
                return [
                    {"name": r[0], "columns": list(r[1]), "is_unique": r[2], "is_primary": r[3]}
                    for r in result
                ]
        except Exception:
            return []

    def get_foreign_keys(self, host, port, database, username, password, schema, table):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type="postgresql")
        try:
            with engine.connect() as conn:
                result = conn.execute(text("""
                    SELECT
                        kcu.column_name,
                        ccu.table_schema AS ref_schema,
                        ccu.table_name AS ref_table,
                        ccu.column_name AS ref_column,
                        tc.constraint_name
                    FROM information_schema.table_constraints tc
                    JOIN information_schema.key_column_usage kcu
                        ON tc.constraint_name = kcu.constraint_name
                        AND tc.table_schema = kcu.table_schema
                    JOIN information_schema.constraint_column_usage ccu
                        ON tc.constraint_name = ccu.constraint_name
                        AND tc.table_schema = ccu.table_schema
                    WHERE tc.constraint_type = 'FOREIGN KEY'
                    AND tc.table_schema = :schema
                    AND tc.table_name = :table
                    ORDER BY tc.constraint_name
                """), {"schema": schema, "table": table}).fetchall()
                return [
                    {"column": r[0], "ref_schema": r[1], "ref_table": r[2], "ref_column": r[3], "constraint_name": r[4]}
                    for r in result
                ]
        except Exception:
            return []

    def get_table_size(self, host, port, database, username, password, schema, table):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type="postgresql")
        try:
            with engine.connect() as conn:
                size = conn.execute(
                    text("SELECT pg_total_relation_size(:tbl)"),
                    {"tbl": f"{schema}.{table}"}
                ).scalar()
                return {"size_bytes": size, "size_formatted": _format_size(size)}
        except Exception:
            return {"size_bytes": None, "size_formatted": "Unknown"}

    def get_role_privileges(self, host, port, database, username, password):
        """Read grants from information_schema, including inherited roles."""
        try:
            from sqlalchemy import create_engine, text
            engine = create_engine(
                self.build_connection_url(host, port, database, username, password),
                pool_pre_ping=True,
                connect_args={"connect_timeout": 10},
            )
            try:
                with engine.connect() as conn:
                    # A superuser bypasses grants entirely, so the grant table
                    # can look empty while the role can do anything.
                    is_super = bool(conn.execute(text(
                        "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
                    )).scalar())
                    rows = conn.execute(text("""
                        SELECT DISTINCT privilege_type
                        FROM information_schema.role_table_grants
                        WHERE grantee IN (
                            SELECT rolname FROM pg_roles
                            WHERE pg_has_role(current_user, oid, 'member')
                        )
                    """)).fetchall()
            finally:
                engine.dispose()
            return self._summarise_privileges([r[0] for r in rows], is_super)
        except Exception as e:
            return self._privileges_unsupported(f"Could not read privileges: {e}")
