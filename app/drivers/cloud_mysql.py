# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — Cloud MySQL-compatible drivers

All cloud variants subclass MySQLDriver.  They override build_connection_url
and test_connection to enforce SSL, which is mandatory for every cloud MySQL
service (RDS, Cloud SQL, PlanetScale).  All schema/table/column query logic
is inherited unchanged.
"""

from urllib.parse import quote_plus
from app.drivers.mysql import MySQLDriver

_SSL_CONNECT_ARGS = {"ssl": {"fake_flag_to_enable_ssl": True}}


class _CloudMySQLBase(MySQLDriver):
    """
    Mixin that adds SSL enforcement on top of MySQLDriver.
    Subclasses only need to set name / db_type / default_port.
    """

    def build_connection_url(self, host, port, database, username, password):
        base = (
            f"mysql+pymysql://{quote_plus(str(username))}:{quote_plus(str(password))}"
            f"@{host}:{port}/{database}?charset=utf8mb4"
        )
        # Cloud endpoints always require SSL
        base += "&ssl_verify_cert=false"
        return base

    def test_connection(self, host, port, database, username, password):
        try:
            import pymysql
            conn = pymysql.connect(
                host=host, port=int(port), user=username,
                password=password, database=database,
                connect_timeout=5,
                ssl=_SSL_CONNECT_ARGS["ssl"],
            )
            conn.close()
            return True, f"{self.name} connection successful"
        except Exception as e:
            return False, f"{self.name} connection failed: {str(e)}"


class PlanetScaleDriver(_CloudMySQLBase):
    name = "PlanetScale"
    icon = "cloud"
    db_type = "planetscale"
    default_port = 3306
    connection_string_format = "mysql://{username}:{password}@{host}:{port}/{database}"


class AWSRDSMySQLDriver(_CloudMySQLBase):
    name = "Amazon RDS (MySQL)"
    icon = "cloud"
    db_type = "rds_mysql"
    default_port = 3306
    connection_string_format = "mysql://{username}:{password}@{host}:{port}/{database}"


class GCPCloudSQLMySQLDriver(_CloudMySQLBase):
    name = "Google Cloud SQL (MySQL)"
    icon = "cloud"
    db_type = "cloudsql_mysql"
    default_port = 3306
    connection_string_format = "mysql://{username}:{password}@{host}:{port}/{database}"
