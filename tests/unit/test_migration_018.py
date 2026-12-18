# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Unit tests for migration 018 — the connection privilege columns.

Migrations auto-apply at boot and a failed one refuses the boot, so a malformed
018 takes the whole deploy down. These checks are static: they read the file,
not a database.
"""
import pathlib
import re

import pytest

MIGRATION = pathlib.Path(__file__).parents[2] / "migrations" / "018_add_connection_privileges.sql"
SCHEMA = pathlib.Path(__file__).parents[2] / "schema.sql"


@pytest.fixture(scope="module")
def sql():
    assert MIGRATION.exists(), "migration 018 is missing"
    return MIGRATION.read_text()


def test_migration_is_transactional(sql):
    assert re.search(r"^BEGIN;", sql, re.M)
    assert re.search(r"^COMMIT;", sql, re.M)


def test_both_columns_are_added(sql):
    assert "role_privileges" in sql
    assert "role_privileges_checked_at" in sql


def test_migration_is_rerunnable(sql):
    # Applied twice (a retried boot, a re-run runner) it must not fail.
    for add in re.findall(r"ADD COLUMN[^,;]*", sql, re.I):
        assert "IF NOT EXISTS" in add.upper(), f"not re-runnable: {add.strip()}"


def test_migration_destroys_nothing(sql):
    body = re.sub(r"--.*", "", sql)
    for verb in ("DROP COLUMN", "DROP TABLE", "DELETE FROM", "TRUNCATE"):
        assert verb not in body.upper(), f"{verb} in an additive migration"


def test_schema_sql_matches_the_migration():
    # A fresh install builds from schema.sql and never runs 018, so the two
    # must agree or new installs lack the columns the code selects.
    schema = SCHEMA.read_text()
    table = re.search(
        r"CREATE TABLE user_database_connections\s*\((.*?)\n\);", schema, re.S
    )
    assert table, "user_database_connections not found in schema.sql"
    body = table.group(1)
    assert "role_privileges" in body
    assert "role_privileges_checked_at" in body


def test_privileges_column_is_jsonb(sql):
    assert re.search(r"role_privileges\s+JSONB", sql, re.I)
