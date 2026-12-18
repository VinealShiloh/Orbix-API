# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Database Driver Registry
Provides get_driver(db_type) factory and DATABASE_TYPES compatibility
"""

from typing import Dict, Any
from app.drivers.base import BaseDriver, SQLDriver
from app.drivers.postgresql import PostgreSQLDriver
from app.drivers.mysql import MySQLDriver
from app.drivers.sqlserver import SQLServerDriver
from app.drivers.cloud_postgres import (
    SupabaseDriver, NeonDriver, AWSRDSPostgresDriver, GCPCloudSQLPostgresDriver,
)
from app.drivers.cloud_mysql import (
    PlanetScaleDriver, AWSRDSMySQLDriver, GCPCloudSQLMySQLDriver,
)
from app.drivers.cloud_sqlserver import AzureSQLDriver
from app.drivers.clickhouse import ClickHouseDriver

# Singleton instances (stateless, safe to share).
#
# OrbixAPI is strictly a SQL/analytics layer — see CLAUDE.md hard rule:
# "Never add NoSQL support. It dilutes the SQL/analytics positioning."
# Any DB type added here MUST be relational + SQL-queryable.
_DRIVERS: Dict[str, BaseDriver] = {
    # Core on-premise drivers
    "postgresql": PostgreSQLDriver(),
    "mysql": MySQLDriver(),
    "sqlserver": SQLServerDriver(),
    # Cloud connectors — Tier 1
    "supabase": SupabaseDriver(),
    "neon": NeonDriver(),
    "rds_postgres": AWSRDSPostgresDriver(),
    "cloudsql_postgres": GCPCloudSQLPostgresDriver(),
    "planetscale": PlanetScaleDriver(),
    "rds_mysql": AWSRDSMySQLDriver(),
    "cloudsql_mysql": GCPCloudSQLMySQLDriver(),
    "azure_sql": AzureSQLDriver(),
    "clickhouse": ClickHouseDriver(),
}


def get_driver(db_type: str) -> BaseDriver:
    """Get driver instance for a database type."""
    driver = _DRIVERS.get(db_type)
    if not driver:
        raise ValueError(f"Unsupported database type: {db_type}")
    return driver


def get_sql_driver(db_type: str) -> SQLDriver:
    """Get driver instance, asserting it is a SQLDriver."""
    driver = get_driver(db_type)
    if not isinstance(driver, SQLDriver):
        raise ValueError(f"Database type '{db_type}' does not support API generation")
    return driver


def get_all_drivers() -> Dict[str, BaseDriver]:
    """Return all registered drivers."""
    return dict(_DRIVERS)


def build_database_types_dict() -> Dict[str, Dict[str, Any]]:
    """
    Build DATABASE_TYPES-compatible dict for templates.
    Same shape as the old DATABASE_TYPES constant in connection_service.py.
    """
    return {key: driver.to_config_dict() for key, driver in _DRIVERS.items()}
