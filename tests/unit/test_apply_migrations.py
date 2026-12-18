# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Tests for scripts/apply_migrations.py — the runner's file-discovery,
version-parsing, and pending-set logic. DB round-trips are covered by
the tests/unit/postgresql-integration suite (out of scope here); this
module unit-tests the pure logic without touching a real database.
"""
from pathlib import Path

from scripts import apply_migrations as m


def _touch(dir: Path, name: str, body: str = "SELECT 1;") -> Path:
    p = dir / name
    p.write_text(body)
    return p


def test_discover_sorts_by_numeric_prefix(tmp_path):
    _touch(tmp_path, "002_beta.sql")
    _touch(tmp_path, "010_kappa.sql")
    _touch(tmp_path, "001_alpha.sql")
    out = m._discover(tmp_path)
    assert [v for v, _ in out] == [1, 2, 10]


def test_discover_ignores_non_migration_files(tmp_path):
    _touch(tmp_path, "001_ok.sql")
    _touch(tmp_path, "README.md", "not a migration")
    _touch(tmp_path, "noprefix.sql", "SELECT 1;")
    _touch(tmp_path, "1_short_prefix.sql", "SELECT 1;")  # needs 3 digits
    out = m._discover(tmp_path)
    assert [v for v, _ in out] == [1]


def test_discover_handles_empty_dir(tmp_path):
    assert m._discover(tmp_path) == []


def test_migration_file_regex_requires_underscore_after_digits():
    # 3-digit prefix + underscore + name + .sql
    assert m.MIGRATION_FILE_RE.match("001_x.sql")
    assert m.MIGRATION_FILE_RE.match("016_add_is_demo.sql")
    # These should NOT match:
    assert not m.MIGRATION_FILE_RE.match("001.sql")            # no underscore
    assert not m.MIGRATION_FILE_RE.match("01_short.sql")       # 2 digits
    assert not m.MIGRATION_FILE_RE.match("0016_extra.sql")     # 4 digits
    assert not m.MIGRATION_FILE_RE.match("abc_wordy.sql")      # no digits
    assert not m.MIGRATION_FILE_RE.match("001_x.txt")          # wrong ext


def test_run_skips_when_migrations_dir_missing(tmp_path, caplog):
    # Point at a nonexistent path — should log a warning and return
    # without raising or attempting a DB connection.
    fake = tmp_path / "does_not_exist"
    m.run(migrations_dir=fake)
    assert any("not found" in r.message for r in caplog.records)


def test_repo_migrations_all_parseable():
    """Sanity: every file in the real migrations/ dir either matches
    the naming convention or is a documented exception (MIGRATIONS.md)."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    migrations = repo_root / "migrations"
    documented_exceptions = {"MIGRATIONS.md"}
    for f in migrations.iterdir():
        if f.name in documented_exceptions:
            continue
        assert m.MIGRATION_FILE_RE.match(f.name), (
            f"Migration file {f.name!r} doesn't match "
            f"NNN_<name>.sql — either rename it or add to the "
            f"documented_exceptions list in this test."
        )
