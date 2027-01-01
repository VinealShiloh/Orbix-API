# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""OrbixAPI - SQL Server Driver"""

from app.drivers.base import SQLDriver, _format_size


class SQLServerDriver(SQLDriver):
    name = "SQL Server"
    icon = "database"
    db_type = "sqlserver"
    default_port = 1433
    supports_schemas = True
    supports_api = True
    connection_string_format = "mssql+pymssql://{username}:{password}@{host}:{port}/{database}"

    def build_connection_url(self, host, port, database, username, password):
        from urllib.parse import quote_plus
        # Without this only the login is encrypted. pymssql before 2.4.3 ignores it.
        return (f"mssql+pymssql://{quote_plus(str(username))}:{quote_plus(str(password))}"
                f"@{host}:{port}/{database}?encryption=require")

    def timeout_connect_args(self, seconds: int) -> dict:
        """pymssql `timeout` is the per-query timeout in seconds."""
        return {"timeout": seconds}

    def test_connection(self, host, port, database, username, password):
        try:
            from sqlalchemy import create_engine, text
            engine = create_engine(
                self.build_connection_url(host, port, database, username, password),
                pool_pre_ping=True
            )
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            engine.dispose()
            return True, "Connection successful"
        except Exception as e:
            if "(20002," in str(e):      # reached, then refused before any login error
                return False, ("Orbix reached the server but could not agree on an encrypted connection, "
                               "which it requires. Update the SQL Server, or check its certificate.")
            return False, f"SQL Server connection failed: {str(e)}"

    def get_schemas(self, host, port, database, username, password):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT schema_name FROM information_schema.schemata
                WHERE schema_name NOT IN ('guest','INFORMATION_SCHEMA','sys','db_owner',
                    'db_accessadmin','db_securityadmin','db_ddladmin',
                    'db_backupoperator','db_datareader','db_datawriter',
                    'db_denydatareader','db_denydatawriter')
                ORDER BY schema_name
            """)).fetchall()
        return [row[0] for row in rows]

    def get_tables(self, host, port, database, username, password, schema):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        tables = []
        with engine.connect() as conn:
            count = self.row_counter(conn)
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
                row_count = count(schema, table_name)
                tables.append({"table_name": table_name, "row_count": row_count, "object_type": object_type})

            # Fetch indexed views (materialized views in SQL Server are indexed views)
            indexed_views = conn.execute(
                text("""
                    SELECT DISTINCT v.name
                    FROM sys.views v
                    JOIN sys.schemas s ON s.schema_id = v.schema_id
                    JOIN sys.indexes i ON i.object_id = v.object_id
                    WHERE s.name = :schema AND i.index_id > 0
                    ORDER BY v.name
                """),
                {"schema": schema}
            ).fetchall()
            # Add indexed views that aren't already in the list as regular views
            existing_names = {t["table_name"] for t in tables}
            for row in indexed_views:
                view_name = row[0]
                if view_name not in existing_names:
                    row_count = count(schema, view_name)
                    tables.append({"table_name": view_name, "row_count": row_count, "object_type": "materialized_view"})
        return tables

    def get_columns(self, host, port, database, username, password, schema, table):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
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
                            AND tc.table_name = kcu.table_name
                        WHERE tc.constraint_type = 'PRIMARY KEY'
                        AND tc.table_schema = :schema AND tc.table_name = :table
                        ORDER BY kcu.ordinal_position
                    """),
                    {"schema": schema, "table": table}
                ).fetchall()
                primary_key = [r[0] for r in pk_result]
                try:
                    count_result = conn.execute(
                        text(f"SELECT COUNT(*) FROM [{schema}].[{table}]")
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
            print(f"[SQLServer] get_columns failed for {schema}.{table}: {type(e).__name__}: {e}")
            return {"columns": [], "primary_key": [], "row_count": None, "column_count": 0,
                    "message": f"SQL Server error: {e}"}

    def quote(self, name):
        return "[" + name.replace("]", "]]") + "]"

    def returning_clause(self, columns):
        if columns:
            col_list = ", ".join(f"INSERTED.{self.quote(c)}" for c in columns)
            return f"OUTPUT {col_list}"
        return "OUTPUT INSERTED.*"

    def aggregate(self, function, column, kind):
        # On whole numbers AVG drops the fraction and SUM overflows at 2 billion.
        if function in ("sum", "avg") and kind.endswith("int"):
            column = f"CAST({column} AS decimal(38, {6 if function == 'avg' else 0}))"
        return f"{function.upper()}({column})"

    def date_prefix(self, column, length):
        return f"CONVERT(char({length}), {column}, 126)"

    def build_pagination(self, limit, offset):
        return "OFFSET :offset ROWS FETCH NEXT :limit ROWS ONLY"

    def needs_order_for_pagination(self):
        return True

    def build_insert(self, fq_table, col_list, val_list, returning):
        return f"INSERT INTO {fq_table} ({col_list}) {returning} VALUES ({val_list})"

    def get_indexes(self, host, port, database, username, password, schema, table):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        try:
            with engine.connect() as conn:
                result = conn.execute(text("""
                    SELECT
                        i.name AS index_name,
                        STRING_AGG(c.name, ',') WITHIN GROUP (ORDER BY ic.key_ordinal) AS columns,
                        i.is_unique,
                        i.is_primary_key
                    FROM sys.indexes i
                    JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
                    JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
                    JOIN sys.tables t ON t.object_id = i.object_id
                    JOIN sys.schemas s ON s.schema_id = t.schema_id
                    WHERE s.name = :schema AND t.name = :table AND i.name IS NOT NULL
                    GROUP BY i.name, i.is_unique, i.is_primary_key
                    ORDER BY i.name
                """), {"schema": schema, "table": table}).fetchall()
                return [
                    {"name": r[0], "columns": r[1].split(",") if r[1] else [], "is_unique": bool(r[2]), "is_primary": bool(r[3])}
                    for r in result
                ]
        except Exception:
            return []

    def get_foreign_keys(self, host, port, database, username, password, schema, table):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        try:
            with engine.connect() as conn:
                result = conn.execute(text("""
                    SELECT
                        COL_NAME(fkc.parent_object_id, fkc.parent_column_id) AS column_name,
                        SCHEMA_NAME(ref_t.schema_id) AS ref_schema,
                        ref_t.name AS ref_table,
                        COL_NAME(fkc.referenced_object_id, fkc.referenced_column_id) AS ref_column,
                        fk.name AS constraint_name
                    FROM sys.foreign_keys fk
                    JOIN sys.foreign_key_columns fkc ON fk.object_id = fkc.constraint_object_id
                    JOIN sys.tables t ON t.object_id = fk.parent_object_id
                    JOIN sys.tables ref_t ON ref_t.object_id = fk.referenced_object_id
                    JOIN sys.schemas s ON s.schema_id = t.schema_id
                    WHERE s.name = :schema AND t.name = :table
                    ORDER BY fk.name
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
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        try:
            with engine.connect() as conn:
                size = conn.execute(text("""
                    SELECT SUM(a.total_pages) * 8 * 1024
                    FROM sys.tables t
                    JOIN sys.schemas s ON s.schema_id = t.schema_id
                    JOIN sys.indexes i ON t.object_id = i.object_id
                    JOIN sys.partitions p ON i.object_id = p.object_id AND i.index_id = p.index_id
                    JOIN sys.allocation_units a ON p.partition_id = a.container_id
                    WHERE s.name = :schema AND t.name = :table
                """), {"schema": schema, "table": table}).scalar()
                return {"size_bytes": size, "size_formatted": _format_size(size)}
        except Exception:
            return {"size_bytes": None, "size_formatted": "Unknown"}

    def get_role_privileges(self, host, port, database, username, password):
        """Read effective database permissions via fn_my_permissions."""
        try:
            from sqlalchemy import create_engine, text
            engine = create_engine(
                self.build_connection_url(host, port, database, username, password),
                pool_pre_ping=True,
            )
            try:
                with engine.connect() as conn:
                    is_super = bool(conn.execute(text(
                        "SELECT IS_SRVROLEMEMBER('sysadmin')"
                    )).scalar())
                    rows = conn.execute(text(
                        "SELECT DISTINCT permission_name "
                        "FROM fn_my_permissions(NULL, 'DATABASE')"
                    )).fetchall()
            finally:
                engine.dispose()
            return self._summarise_privileges([r[0] for r in rows], is_super)
        except Exception as e:
            return self._privileges_unsupported(f"Could not read privileges: {e}")
