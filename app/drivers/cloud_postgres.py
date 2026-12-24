# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — Cloud PostgreSQL-compatible drivers

All cloud variants inherit every query/schema method from PostgreSQLDriver.
Only the connection URL and display metadata differ.  PostgreSQLDriver already
appends ?sslmode=require for hosts that resolve to a public address, which
covers every managed service here.
"""

from app.drivers.postgresql import PostgreSQLDriver


class SupabaseDriver(PostgreSQLDriver):
    name = "Supabase"
    icon = "cloud"
    db_type = "supabase"
    default_port = 5432
    connection_string_format = "postgresql://{username}:{password}@{host}:{port}/{database}"


class NeonDriver(PostgreSQLDriver):
    """
    Neon serverless Postgres.  Always connects over SSL (pooled endpoint on
    port 5432; direct on 5432).  sslmode=require is already appended by
    build_connection_url for hosts that resolve to a public address.
    """
    name = "Neon"
    icon = "cloud"
    db_type = "neon"
    default_port = 5432
    connection_string_format = "postgresql://{username}:{password}@{host}:{port}/{database}"


class AWSRDSPostgresDriver(PostgreSQLDriver):
    name = "Amazon RDS (PostgreSQL)"
    icon = "cloud"
    db_type = "rds_postgres"
    default_port = 5432
    connection_string_format = "postgresql://{username}:{password}@{host}:{port}/{database}"


class GCPCloudSQLPostgresDriver(PostgreSQLDriver):
    name = "Google Cloud SQL (PostgreSQL)"
    icon = "cloud"
    db_type = "cloudsql_postgres"
    default_port = 5432
    connection_string_format = "postgresql://{username}:{password}@{host}:{port}/{database}"
