# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""OrbixAPI - MySQL Driver"""

import json
import re
from datetime import datetime
from app.drivers.base import SQLDriver, _format_size

_NUMBERS = {"tinyint", "smallint", "mediumint", "int", "bigint", "decimal", "float", "double", "year"}
_NUMBER = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")

# Column type codes in the MySQL protocol
_TINYINT, _JSON = 1, 245


class MySQLDriver(SQLDriver):
    name = "MySQL"
    icon = "storage"
    db_type = "mysql"
    default_port = 3306
    supports_schemas = False
    supports_api = True
    connection_string_format = "mysql://{username}:{password}@{host}:{port}/{database}"

    def build_connection_url(self, host, port, database, username, password):
        from urllib.parse import quote_plus
        return f"mysql+pymysql://{quote_plus(str(username))}:{quote_plus(str(password))}@{host}:{port}/{database}?charset=utf8mb4"

    def timeout_connect_args(self, seconds: int) -> dict:
        """
        init_command runs once per pooled connection. MySQL 5.7.8+ and MariaDB
        10.1+ name this setting differently, count it differently, and refuse
        each other's. Each runs only its own versioned comment.
        """
        return {"init_command": (
            "SET @orbix = 1 "
            f"/*!50708 , SESSION max_execution_time = {seconds * 1000} */ "
            f"/*M!100100 , SESSION max_statement_time = {seconds} */"
        )}

    def test_connection(self, host, port, database, username, password):
        try:
            import pymysql
            conn = pymysql.connect(
                host=host, port=port, user=username,
                password=password, database=database,
                connect_timeout=5
            )
            conn.close()
            return True, "MySQL connection successful"
        except Exception as e:
            return False, f"MySQL connection failed: {str(e)}"

    def get_schemas(self, host, port, database, username, password):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT schema_name FROM information_schema.schemata
                WHERE schema_name NOT IN ('information_schema','mysql','performance_schema','sys')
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
                primary_key = self.get_primary_key(engine, schema, table)
                try:
                    count_result = conn.execute(
                        text(f"SELECT COUNT(*) FROM `{schema}`.`{table}`")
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
            print(f"[MySQL] get_columns failed for {schema}.{table}: {type(e).__name__}: {e}")
            return {"columns": [], "primary_key": [], "row_count": None, "column_count": 0,
                    "message": f"MySQL error: {e}"}

    def get_primary_key(self, engine, schema, table):
        # Not table_constraints: MariaDB hides it from a login that can only
        # SELECT, and every key in MySQL has the same name, PRIMARY.
        from sqlalchemy import text
        with engine.connect() as conn:
            rows = conn.execute(
                text("""
                    SELECT column_name FROM information_schema.statistics
                    WHERE index_name = 'PRIMARY'
                      AND table_schema = :schema AND table_name = :table
                    ORDER BY seq_in_index
                """),
                {"schema": schema, "table": table},
            ).fetchall()
        return [r[0] for r in rows]

    def value_checker(self, engine, schema, table):
        # MySQL does not refuse a bad value, it guesses: 'abc' and 'true' are 0,
        # '7abc' is 7. That returns the wrong rows, so check first.
        from sqlalchemy import text
        with engine.connect() as conn:
            types = {name: str(kind).lower() for name, kind in conn.execute(
                text("""
                    SELECT column_name, data_type FROM information_schema.columns
                    WHERE table_schema = :schema AND table_name = :table
                """),
                {"schema": schema, "table": table},
            ).fetchall()}

        def check(column, value):
            kind = types.get(column)
            if kind == "tinyint" and value.lower() in ("true", "false"):
                return "1" if value.lower() == "true" else "0"
            if kind in _NUMBERS and not _NUMBER.fullmatch(value.strip()):
                raise ValueError(value)
            if kind in ("date", "datetime", "timestamp"):
                try:
                    datetime.fromisoformat(value)
                except ValueError:
                    datetime.strptime(value, "%Y-%m-%d")   # also 2026-1-5
            return value

        return check

    def decoders(self, result):
        found = {}
        for i, column in enumerate(result.cursor.description):
            if column[1] == _JSON:
                found[i] = lambda v: v if v is None else json.loads(v)
            elif column[1] == _TINYINT and column[3] == 1:
                # BOOLEAN is TINYINT(1), which can also hold other numbers. Keep those.
                found[i] = lambda v: bool(v) if v in (0, 1) else v
        return found

    def quote(self, name):
        return "`" + name.replace("`", "``") + "`"

    def returning_clause(self, columns):
        return ""

    def date_prefix(self, column, length):
        return f"LEFT(CAST({column} AS CHAR), {length})"

    def build_pagination(self, limit, offset):
        return "LIMIT :limit OFFSET :offset"

    def build_insert(self, fq_table, col_list, val_list, returning):
        return f"INSERT INTO {fq_table} ({col_list}) VALUES ({val_list})"

    def needs_lastrowid_fallback(self):
        return True

    def get_indexes(self, host, port, database, username, password, schema, table):
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        try:
            with engine.connect() as conn:
                result = conn.execute(text("""
                    SELECT
                        INDEX_NAME,
                        GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) AS columns,
                        CASE WHEN NON_UNIQUE = 0 THEN 1 ELSE 0 END AS is_unique,
                        CASE WHEN INDEX_NAME = 'PRIMARY' THEN 1 ELSE 0 END AS is_primary
                    FROM information_schema.statistics
                    WHERE TABLE_SCHEMA = :schema AND TABLE_NAME = :table
                    GROUP BY INDEX_NAME, NON_UNIQUE
                    ORDER BY INDEX_NAME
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
                        kcu.COLUMN_NAME,
                        kcu.REFERENCED_TABLE_SCHEMA,
                        kcu.REFERENCED_TABLE_NAME,
                        kcu.REFERENCED_COLUMN_NAME,
                        kcu.CONSTRAINT_NAME
                    FROM information_schema.KEY_COLUMN_USAGE kcu
                    WHERE kcu.TABLE_SCHEMA = :schema
                    AND kcu.TABLE_NAME = :table
                    AND kcu.REFERENCED_TABLE_NAME IS NOT NULL
                    ORDER BY kcu.CONSTRAINT_NAME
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
                    SELECT DATA_LENGTH + INDEX_LENGTH
                    FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA = :schema AND TABLE_NAME = :table
                """), {"schema": schema, "table": table}).scalar()
                return {"size_bytes": size, "size_formatted": _format_size(size)}
        except Exception:
            return {"size_bytes": None, "size_formatted": "Unknown"}

    def get_role_privileges(self, host, port, database, username, password):
        """Parse SHOW GRANTS, which MySQL returns as GRANT <verbs> ON <scope>."""
        try:
            from sqlalchemy import create_engine, text
            engine = create_engine(
                self.build_connection_url(host, port, database, username, password),
                pool_pre_ping=True,
                connect_args={"connect_timeout": 10},
            )
            try:
                with engine.connect() as conn:
                    rows = conn.execute(text("SHOW GRANTS FOR CURRENT_USER()")).fetchall()
            finally:
                engine.dispose()

            privileges, is_super = [], False
            for row in rows:
                grant = str(row[0])
                head = grant.split(" ON ")[0]
                if not head.upper().startswith("GRANT"):
                    continue
                verbs = head[len("GRANT"):].strip()
                for verb in verbs.split(","):
                    verb = verb.strip().upper()
                    # "ALL PRIVILEGES" is every privilege, write included.
                    if verb.startswith("ALL PRIVILEGES") or verb == "ALL":
                        is_super = True
                    elif verb:
                        privileges.append(verb.split("(")[0].strip())
            return self._summarise_privileges(privileges, is_super)
        except Exception as e:
            return self._privileges_unsupported(f"Could not read privileges: {e}")
