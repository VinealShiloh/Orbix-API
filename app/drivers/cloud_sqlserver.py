# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — Cloud SQL Server drivers

Azure SQL requires encrypted connections.  We use pyodbc (ODBC Driver 18)
instead of pymssql because pyodbc exposes Encrypt=yes cleanly in the URL.

If ODBC Driver 18 is not installed the driver falls back to pymssql with
the conn_properties workaround so it still works on stock Docker images.
"""

from urllib.parse import quote_plus
from app.drivers.sqlserver import SQLServerDriver


class AzureSQLDriver(SQLServerDriver):
    name = "Azure SQL"
    icon = "cloud"
    db_type = "azure_sql"
    default_port = 1433
    connection_string_format = "mssql+pyodbc://{username}:{password}@{host}:{port}/{database}"

    def build_connection_url(self, host, port, database, username, password):
        u = quote_plus(str(username))
        p = quote_plus(str(password))
        try:
            # Prefer pyodbc with ODBC Driver 18 (ships with Azure SQL tooling)
            import pyodbc  # noqa: F401
            driver = "ODBC+Driver+18+for+SQL+Server"
            return (
                f"mssql+pyodbc://{u}:{p}@{host}:{port}/{database}"
                f"?driver={driver}&Encrypt=yes&TrustServerCertificate=no"
            )
        except ImportError:
            # Fallback: pymssql — Encrypt via conn_properties is honoured by FreeTDS 1.x+
            return (
                f"mssql+pymssql://{u}:{p}@{host}:{port}/{database}"
                f"?conn_properties=Encrypt%3Dyes%3B"
            )

    def test_connection(self, host, port, database, username, password):
        try:
            from sqlalchemy import create_engine, text
            engine = create_engine(
                self.build_connection_url(host, port, database, username, password),
                pool_pre_ping=True,
            )
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            engine.dispose()
            return True, "Azure SQL connection successful"
        except Exception as e:
            return False, f"Azure SQL connection failed: {str(e)}"
