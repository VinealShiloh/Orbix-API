# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Unit tests for BaseDriver privilege reporting.

The UI used to claim a write-capable role was refused on save. It never was —
`create_connection` only opened and closed a socket. These tests pin the
replacement behaviour: Orbix reads what the role may do, reports it, and does
not block it.

The safety-critical property is the direction of the unknown: a privilege the
driver does not recognise must count as a write, so an unfamiliar grant errs
toward warning rather than toward a reassuring "read-only".
"""
import pytest

from app.drivers.base import BaseDriver
from app.drivers import get_all_drivers

BASE_ENGINES = ["postgresql", "mysql", "sqlserver", "clickhouse"]


def test_select_alone_is_read_only():
    r = BaseDriver._summarise_privileges(["SELECT"])
    assert r["can_write"] is False
    assert r["write_privileges"] == []
    assert r["message"] == "Read-only."


def test_insert_makes_the_role_write_capable():
    r = BaseDriver._summarise_privileges(["SELECT", "INSERT"])
    assert r["can_write"] is True
    assert r["write_privileges"] == ["INSERT"]


def test_unknown_privilege_counts_as_a_write():
    # The whole point: an unrecognised grant must not read as safe.
    r = BaseDriver._summarise_privileges(["SELECT", "SOME_FUTURE_GRANT"])
    assert r["can_write"] is True
    assert "SOME_FUTURE_GRANT" in r["write_privileges"]


def test_superuser_is_write_capable_even_with_no_grants():
    # A superuser bypasses the grant tables entirely.
    r = BaseDriver._summarise_privileges([], is_superuser=True)
    assert r["can_write"] is True
    assert r["is_superuser"] is True
    assert "Superuser" in r["message"]


def test_names_are_normalised_and_deduplicated():
    r = BaseDriver._summarise_privileges([" select ", "SELECT", "Select"])
    assert r["privileges"] == ["SELECT"]


def test_empty_and_none_entries_are_dropped():
    r = BaseDriver._summarise_privileges(["SELECT", None, "", "  "])
    assert r["privileges"] == ["SELECT"]
    assert r["can_write"] is False


def test_no_privileges_reports_honestly():
    r = BaseDriver._summarise_privileges([])
    assert r["supported"] is True
    assert r["can_write"] is False
    assert "No privileges" in r["message"]


def test_unsupported_shape_never_claims_read_only():
    # A failed read must not look like a read-only role.
    drv = get_all_drivers()["postgresql"]
    r = drv._privileges_unsupported("boom")
    assert r["supported"] is False
    assert r["can_write"] is None, "unknown must stay unknown, never False"
    assert r["privileges"] == []


@pytest.mark.parametrize("engine", BASE_ENGINES)
def test_every_base_driver_implements_its_own_read(engine):
    drv = get_all_drivers()[engine]
    assert "get_role_privileges" in type(drv).__dict__, (
        f"{engine} inherits the default and would silently report 'not supported'"
    )


def test_cloud_variants_inherit_from_their_parent():
    drivers = get_all_drivers()
    for name in ("supabase", "neon"):
        if name in drivers:
            qualname = drivers[name].get_role_privileges.__qualname__
            assert qualname.startswith("PostgreSQLDriver")


def test_read_only_set_contains_no_mutating_verb():
    mutating = {"INSERT", "UPDATE", "DELETE", "TRUNCATE", "DROP", "ALTER", "CREATE"}
    assert not (BaseDriver.READ_ONLY_PRIVILEGES & mutating)
