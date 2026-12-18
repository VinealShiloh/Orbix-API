# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Unit tests for app.core.log_filters — the predicates that decide what counts
as an error in every analytics figure.

These matter because they are the difference between "the write blocker is
working" and "the API is failing". Before 2026-12-11 a refused write scored
against the error rate, so the one guarantee the product is built on made its
own dashboard look broken.

The rule under test, in both directions:
  - 405 on a mutating verb  -> a refusal, NOT an error
  - 405 on GET              -> a disabled endpoint, which IS an error
"""
import re

from app.core.log_filters import sql_error, sql_refused_write

WRITE_VERBS = ("POST", "PUT", "PATCH", "DELETE")


def test_refused_predicate_names_every_write_verb():
    sql = sql_refused_write()
    for verb in WRITE_VERBS:
        assert f"'{verb}'" in sql, f"{verb} missing from the refusal predicate"


def test_refused_predicate_excludes_get():
    # A 405 on GET is a disabled endpoint, not the write blocker.
    assert "'GET'" not in sql_refused_write()


def test_error_predicate_subtracts_refusals():
    sql = sql_error()
    assert "status_code >= 400" in sql
    assert "NOT (" in sql
    assert sql_refused_write() in sql


def test_alias_is_applied_to_every_column_reference():
    aliased = sql_error("al")
    # Every column mention must carry the alias, or the SQL is ambiguous in a JOIN.
    assert "al.status_code" in aliased
    assert "al.method" in aliased
    assert re.search(r"(?<!al\.)\bstatus_code\b", aliased) is None
    assert re.search(r"(?<!al\.)\bmethod\b", aliased) is None


def test_no_alias_leaves_bare_columns():
    plain = sql_error()
    assert "status_code" in plain
    assert "al." not in plain


def test_predicates_are_stable_across_calls():
    # They are interpolated into SQL; non-determinism would be a cache hazard.
    assert sql_error() == sql_error()
    assert sql_refused_write("x") == sql_refused_write("x")


def test_no_route_counts_errors_with_a_raw_predicate():
    """
    Every error-rate query must route through these helpers.

    Monitoring was missed in the first pass and kept its own
    `status_code >= 400`, so it reported 16.1% while Analytics reported 0.8%
    for the same traffic. Only running both screens side by side revealed it.
    """
    import pathlib

    routes = pathlib.Path(__file__).parents[2] / "app" / "routes"
    offenders = [
        p.name for p in routes.glob("*.py")
        if "status_code >= 400" in p.read_text()
    ]
    assert not offenders, (
        f"{offenders} count errors with a raw predicate; use sql_error() so "
        f"every screen reports the same number"
    )
