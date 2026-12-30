# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Every dialect Orbix speaks must cap a single query server-side.

Without this, one slow query against a large unindexed table holds a worker
open for as long as the user's database will run it. The failure mode is
silent — a driver that returns {} still works, it just never times out — so
the check is "each dialect returns something", not "the call does not raise".
"""

import pytest

from app.drivers import get_sql_driver

# One per dialect. Cloud connectors subclass these and inherit the behaviour.
DIALECTS = ["postgresql", "mysql", "sqlserver", "clickhouse"]


@pytest.mark.parametrize("db_type", DIALECTS)
def test_every_dialect_defines_a_timeout(db_type):
    args = get_sql_driver(db_type).timeout_connect_args(30)
    assert args, f"{db_type} has no statement timeout — queries run unbounded"


@pytest.mark.parametrize(
    "db_type,expected",
    [
        ("postgresql", {"options": "-c statement_timeout=30000"}),   # ms
        # MySQL in ms, MariaDB in seconds; each skips the other's comment
        ("mysql", {"init_command": "SET @orbix = 1 /*!50708 , SESSION max_execution_time = 30000 */ "
                                   "/*M!100100 , SESSION max_statement_time = 30 */"}),
        ("sqlserver", {"timeout": 30}),                              # seconds
        ("clickhouse", {"max_execution_time": 30}),                  # seconds
    ],
)
def test_timeout_uses_each_dialects_own_unit(db_type, expected):
    """A unit mix-up turns a 30s cap into 30ms or 8 hours, both silently."""
    assert get_sql_driver(db_type).timeout_connect_args(30) == expected


def test_cloud_connectors_inherit_the_timeout():
    """Supabase/Neon/PlanetScale etc. must not quietly lose the cap."""
    for db_type in ["supabase", "neon", "planetscale"]:
        driver = get_sql_driver(db_type)
        assert driver.timeout_connect_args(30), f"{db_type} lost its timeout"
