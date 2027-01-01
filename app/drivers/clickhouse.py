# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""OrbixAPI - ClickHouse Driver"""

from urllib.parse import quote_plus
from app.drivers.base import SQLDriver, _format_size


class ClickHouseDriver(SQLDriver):
    name = "ClickHouse"
    icon = "database"
    db_type = "clickhouse"
    default_port = 8123
    supports_schemas = True   # ClickHouse "databases" map to schemas
    supports_api = True
    connection_string_format = "clickhouse://{username}:{password}@{host}:{port}/{database}"

    def build_connection_url(self, host, port, database, username, password):
        u = quote_plus(str(username))
        p = quote_plus(str(password))
        base = f"clickhousedb://{u}:{p}@{host}:{port}/{database}"
        # ClickHouse Cloud and most managed instances require HTTPS (8443).
        # For self-hosted HTTP (8123) we skip SSL; for anything else enforce it.
        if host not in ("localhost", "127.0.0.1", "::1") and str(port) == "8443":
            base += "?secure=true"
        return base

    def timeout_connect_args(self, seconds: int) -> dict:
        """
        clickhouse_connect routes any keyword it does not recognise into the
        session settings (see create_client's generic_args handling), so this
        becomes the server setting of the same name. ClickHouse counts
        max_execution_time in seconds, not milliseconds.
        """
        return {"max_execution_time": seconds}

    def test_connection(self, host, port, database, username, password):
        try:
            import clickhouse_connect
            secure = host not in ("localhost", "127.0.0.1", "::1") and int(port) == 8443
            client = clickhouse_connect.get_client(
                host=host,
                port=int(port),
                username=username,
                password=password,
                database=database,
                secure=secure,
                connect_timeout=10,
            )
            client.ping()
            client.close()
            return True, "ClickHouse connection successful"
        except Exception as e:
            return False, f"ClickHouse connection failed: {str(e)}"

    def get_schemas(self, host, port, database, username, password):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT name FROM system.databases
                WHERE name NOT IN ('system', 'information_schema', '_temporary_and_external_tables', 'INFORMATION_SCHEMA')
                ORDER BY name
            """)).fetchall()
        return [r[0] for r in rows]

    def get_tables(self, host, port, database, username, password, schema):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        tables = []
        with engine.connect() as conn:
            count = self.row_counter(conn)
            rows = conn.execute(
                text("SELECT name, engine FROM system.tables WHERE database = :schema ORDER BY name"),
                {"schema": schema},
            ).fetchall()
            for name, engine_type in rows:
                row_count = count(schema, name)
                tables.append({
                    "table_name": name,
                    "row_count": row_count,
                    "object_type": "view" if "View" in (engine_type or "") else "table",
                })
        return tables

    def get_columns(self, host, port, database, username, password, schema, table):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        try:
            with engine.connect() as conn:
                rows = conn.execute(
                    text("""
                        SELECT name, type, default_kind, default_expression
                        FROM system.columns
                        WHERE database = :schema AND table = :table
                        ORDER BY position
                    """),
                    {"schema": schema, "table": table},
                ).fetchall()
                columns = [
                    {"name": r[0], "type": r[1], "nullable": True, "default": r[3] or None}
                    for r in rows
                ]
                primary_key = self.get_primary_key(engine, schema, table)
                row_count = None
                try:
                    row_count = conn.execute(
                        text(f"SELECT COUNT(*) FROM `{schema}`.`{table}`")
                    ).scalar()
                except Exception:
                    pass
                return {
                    "columns": columns,
                    "primary_key": primary_key,
                    "row_count": row_count,
                    "column_count": len(columns),
                }
        except Exception as e:
            print(f"[ClickHouse] get_columns failed for {schema}.{table}: {e}")
            return {"columns": [], "primary_key": [], "row_count": None, "column_count": 0}

    def get_primary_key(self, engine, schema, table):
        # ClickHouse has no table_constraints. A key can be an expression, such as
        # toDate(ts), which is not a column we can look up.
        from sqlalchemy import text
        with engine.connect() as conn:
            key = conn.execute(
                text("SELECT primary_key FROM system.tables WHERE database = :schema AND name = :table"),
                {"schema": schema, "table": table},
            ).scalar() or ""
            columns = {r[0] for r in conn.execute(
                text("SELECT name FROM system.columns WHERE database = :schema AND table = :table"),
                {"schema": schema, "table": table},
            ).fetchall()}
        parts = [p.strip().strip("`") for p in key.split(",")]
        return parts if set(parts) <= columns else []

    def quote(self, name):
        return "`" + name.replace("`", "``") + "`"

    def returning_clause(self, columns):
        # ClickHouse does not support RETURNING
        return ""

    def aggregate(self, function, column, kind):
        if function in ("sum", "avg") and "int" in kind:
            column = f"toInt256({column})"       # a 64-bit sum wraps round to a negative number
        return f"{function}OrNull({column})"     # plain min and sum answer 0 when no row matches

    def date_prefix(self, column, length):
        return f"substring(toString({column}), 1, {length})"

    def build_pagination(self, limit, offset):
        return "LIMIT :limit OFFSET :offset"

    def build_insert(self, fq_table, col_list, val_list, returning):
        return f"INSERT INTO {fq_table} ({col_list}) VALUES ({val_list})"

    def get_table_size(self, host, port, database, username, password, schema, table):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        try:
            with engine.connect() as conn:
                size = conn.execute(
                    text("""
                        SELECT sum(bytes_on_disk)
                        FROM system.parts
                        WHERE database = :schema AND table = :table AND active
                    """),
                    {"schema": schema, "table": table},
                ).scalar()
            return {"size_bytes": size, "size_formatted": _format_size(size)}
        except Exception:
            return {"size_bytes": None, "size_formatted": "Unknown"}

    def get_role_privileges(self, host, port, database, username, password):
        """Parse SHOW GRANTS, which ClickHouse returns in MySQL-like form."""
        try:
            from sqlalchemy import create_engine, text
            engine = create_engine(
                self.build_connection_url(host, port, database, username, password),
                pool_pre_ping=True,
            )
            try:
                with engine.connect() as conn:
                    rows = conn.execute(text("SHOW GRANTS")).fetchall()
            finally:
                engine.dispose()

            privileges, is_super = [], False
            for row in rows:
                grant = str(row[0])
                head = grant.split(" ON ")[0]
                if not head.upper().startswith("GRANT"):
                    continue
                for verb in head[len("GRANT"):].strip().split(","):
                    verb = verb.strip().upper()
                    if verb.startswith("ALL"):
                        is_super = True
                    elif verb:
                        privileges.append(verb.split("(")[0].strip())
            return self._summarise_privileges(privileges, is_super)
        except Exception as e:
            return self._privileges_unsupported(f"Could not read privileges: {e}")
