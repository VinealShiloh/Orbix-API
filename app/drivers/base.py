# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Database Driver Base Classes
Abstract interfaces for all database drivers
"""

import time
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional, Tuple


def _format_size(size_bytes) -> str:
    """Format bytes into human-readable string."""
    if size_bytes is None:
        return "Unknown"
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if abs(size_bytes) < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} PB"


class BaseDriver(ABC):
    """
    Base class for all database drivers (SQL and NoSQL).
    Each driver provides metadata about its DB type and methods
    for connection testing and schema/table browsing.
    """

    name: str
    icon: str
    db_type: str
    default_port: int
    supports_schemas: bool
    supports_api: bool
    connection_string_format: str

    @abstractmethod
    def test_connection(
        self, host: str, port: int, database: str,
        username: str, password: str
    ) -> Tuple[bool, str]:
        ...

    @abstractmethod
    def get_schemas(
        self, host: str, port: int, database: str,
        username: str, password: str
    ) -> List[str]:
        ...

    @abstractmethod
    def get_tables(
        self, host: str, port: int, database: str,
        username: str, password: str, schema: str
    ) -> List[Dict[str, Any]]:
        ...

    def get_columns(
        self, host: str, port: int, database: str,
        username: str, password: str, schema: str, table: str
    ) -> Optional[Dict[str, Any]]:
        return {
            "columns": [],
            "primary_key": None,
            "row_count": None,
            "column_count": 0,
            "message": f"Metadata extraction not yet supported for {self.name}"
        }

    def get_row_data(
        self, host: str, port: int, database: str,
        username: str, password: str, schema: str, table: str,
        limit: int = 50, offset: int = 0
    ) -> Dict[str, Any]:
        """Preview rows from a table/collection."""
        return {"columns": [], "rows": [], "total_count": 0}

    def get_table_size(
        self, host: str, port: int, database: str,
        username: str, password: str, schema: str, table: str
    ) -> Dict[str, Any]:
        """Get storage size of a table/collection."""
        return {"size_bytes": None, "size_formatted": "Unknown"}

    # Privileges that cannot modify data. Anything a server reports which is not
    # in this set is treated as a write, so an unfamiliar grant errs toward
    # "this role can write" rather than toward a reassuring answer. Defined once
    # here so no driver can disagree about what a write is.
    READ_ONLY_PRIVILEGES = frozenset({
        "SELECT", "USAGE", "CONNECT", "TEMPORARY", "TEMP", "EXECUTE",
        "SHOW", "SHOW DATABASES", "SHOW VIEW", "PROCESS", "REPLICATION CLIENT",
        "VIEW DEFINITION", "VIEW ANY DEFINITION",
        "VIEW ANY COLUMN ENCRYPTION KEY DEFINITION", "VIEW ANY COLUMN MASTER KEY DEFINITION",
    })

    @classmethod
    def _summarise_privileges(cls, privileges, is_superuser=False):
        """Shape a driver's raw privilege names into the reported result."""
        # Strip first, then drop: a whitespace-only grant would otherwise
        # survive as "" and count as a write, since "" is not a known
        # read-only privilege.
        names = sorted({n for n in (str(p).strip().upper() for p in privileges if p) if n})
        writes = [p for p in names if p not in cls.READ_ONLY_PRIVILEGES]
        can_write = bool(writes) or bool(is_superuser)
        if is_superuser:
            message = "Superuser — holds every privilege regardless of grants."
        elif writes:
            message = "Can modify data: " + ", ".join(writes) + "."
        elif names:
            message = "Read-only."
        else:
            message = "No privileges reported on this database."
        return {
            "supported": True,
            "can_write": can_write,
            "is_superuser": bool(is_superuser),
            "privileges": names,
            "write_privileges": writes,
            "message": message,
        }

    def _privileges_unsupported(self, detail=None):
        """The shape returned when privileges cannot be read."""
        return {
            "supported": False,
            "can_write": None,
            "is_superuser": None,
            "privileges": [],
            "write_privileges": [],
            "message": detail or f"Privilege reporting is not supported for {self.name}",
        }

    def get_role_privileges(
        self, host: str, port: int, database: str,
        username: str, password: str
    ) -> Dict[str, Any]:
        """
        Report what the connecting role is allowed to do.

        Reporting only. Orbix refuses writes at the transport layer regardless
        of what the role holds, so a write-capable role is shown, never blocked
        — refusing one would break every deployment whose role holds INSERT.
        """
        return self._privileges_unsupported()

    def to_config_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "icon": self.icon,
            "default_port": self.default_port,
            "supports_schemas": self.supports_schemas,
            "connection_string_format": self.connection_string_format,
        }


class SQLDriver(BaseDriver):
    """
    Extended base for SQL databases that support API generation.
    Adds query-building methods used by api_proxy.py.
    """
    supports_api: bool = True

    @abstractmethod
    def build_connection_url(
        self, host: str, port: int, database: str,
        username: str, password: str
    ) -> str:
        ...

    @abstractmethod
    def quote(self, name: str) -> str:
        ...

    def qualified_table(self, schema: str, table: str) -> str:
        return f"{self.quote(schema)}.{self.quote(table)}"

    def select_clause(self, columns: Optional[List[str]]) -> str:
        if columns:
            return ", ".join(self.quote(c) for c in columns)
        return "*"

    @abstractmethod
    def returning_clause(self, columns: Optional[List[str]]) -> str:
        ...

    @abstractmethod
    def build_pagination(self, limit: int, offset: int) -> str:
        ...

    def needs_order_for_pagination(self) -> bool:
        return False

    def row_counter(self, conn, seconds: float = 10):
        """
        A function (schema, table) that counts rows, or returns None if it can't.
        Counts are a nicety: past `seconds` in all it stops counting, so that slow
        views do not keep a list of tables waiting.
        """
        from sqlalchemy import text
        started = time.monotonic()

        def count(schema, table):
            if time.monotonic() - started > seconds:
                return None
            try:
                return conn.execute(text(f"SELECT COUNT(*) FROM {self.qualified_table(schema, table)}")).scalar()
            except Exception:
                conn.rollback()   # or Postgres refuses every later query
                return None

        return count

    def value_checker(self, engine, schema: str, table: str):
        """
        A function (column, value) that returns the value to compare with, or
        raises ValueError. None where the database refuses a bad value itself.
        """
        return None

    def decoders(self, result) -> Dict[int, Any]:
        """{column position: function} for values the database driver leaves raw."""
        return {}

    def aggregate(self, function: str, column: str, kind: str) -> str:
        """One calculation over a quoted column. `kind` is the column's type, lower case."""
        return f"{function.upper()}({column})"

    @abstractmethod
    def date_prefix(self, column: str, length: int) -> str:
        """The first `length` characters of a date as YYYY-MM-DD: 4 year, 7 month, 10 day."""
        ...

    def timeout_connect_args(self, seconds: int) -> Dict[str, Any]:
        """
        SQLAlchemy `connect_args` that make the server cancel any statement
        running longer than `seconds`. Applied once, centrally, in
        app.core.engine.get_user_database_engine — never per call site.

        Server-side on purpose: a client-side timeout abandons the socket but
        leaves the query burning CPU on the user's database. Cloud variants
        inherit their dialect's implementation unchanged.

        Default is {} — a dialect with no implementation gets no timeout
        rather than a silently wrong one.
        """
        return {}

    @abstractmethod
    def build_insert(
        self, fq_table: str, col_list: str, val_list: str,
        returning: str
    ) -> str:
        ...

    def needs_lastrowid_fallback(self) -> bool:
        return False

    def get_primary_key(self, engine, schema: str, table: str) -> List[str]:
        """Get primary key column names for a table via information_schema."""
        from sqlalchemy import text
        with engine.connect() as conn:
            result = conn.execute(
                text("""
                    SELECT kcu.column_name
                    FROM information_schema.table_constraints tc
                    JOIN information_schema.key_column_usage kcu
                        ON tc.constraint_name = kcu.constraint_name
                        AND tc.table_schema = kcu.table_schema
                        AND tc.table_name = kcu.table_name
                    WHERE tc.constraint_type = 'PRIMARY KEY'
                    AND tc.table_schema = :schema
                    AND tc.table_name = :table
                    ORDER BY kcu.ordinal_position
                """),
                {"schema": schema, "table": table}
            ).fetchall()
            return [row[0] for row in result]

    def get_row_data(
        self, host: str, port: int, database: str,
        username: str, password: str, schema: str, table: str,
        limit: int = 50, offset: int = 0
    ) -> Dict[str, Any]:
        """Preview rows using driver's own quoting and pagination."""
        from app.core.engine import get_user_database_engine
        from sqlalchemy import text
        engine = get_user_database_engine(host, port, database, username, password, db_type=self.db_type)
        fq_table = self.qualified_table(schema, table)
        with engine.connect() as conn:
            total = conn.execute(text(f"SELECT COUNT(*) FROM {fq_table}")).scalar()
            query = f"SELECT * FROM {fq_table}"
            if self.needs_order_for_pagination():
                query += " ORDER BY (SELECT NULL)"
            query += " " + self.build_pagination(limit, offset)
            result = conn.execute(text(query), {"limit": limit, "offset": offset})
            columns = list(result.keys())
            rows = [dict(zip(columns, row)) for row in result.fetchall()]
            return {"columns": columns, "rows": rows, "total_count": total}

    def get_indexes(
        self, host: str, port: int, database: str,
        username: str, password: str, schema: str, table: str
    ) -> List[Dict[str, Any]]:
        """Get index information for a table. Override in each SQL driver."""
        return []

    def get_foreign_keys(
        self, host: str, port: int, database: str,
        username: str, password: str, schema: str, table: str
    ) -> List[Dict[str, Any]]:
        """Get foreign key relationships. Override in each SQL driver."""
        return []

    def execute_read_query(
        self, engine, query: str, params: dict = None
    ) -> Dict[str, Any]:
        """Execute a read-only SQL query. Only SELECT statements allowed."""
        from sqlalchemy import text
        normalized = query.strip().upper()
        if not normalized.startswith("SELECT"):
            raise ValueError("Only SELECT queries are allowed")
        with engine.connect() as conn:
            result = conn.execute(text(query), params or {})
            columns = list(result.keys())
            rows = [dict(zip(columns, row)) for row in result.fetchall()]
            return {"columns": columns, "rows": rows}
