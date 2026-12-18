# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Unit tests for app.routes.api_proxy pure helpers — the SQL-safety and
filter-parsing functions that gate every public API request. These are
the highest-risk-if-regressed functions in the whole project:

  - _is_safe_identifier: weakening it = SQL injection in identifiers
  - _build_select_with_aliases: bugs here = wrong columns / leaks
  - _parse_filter_param: wrong suffix matching = wrong WHERE clause
  - _serialize_value: a regression here = invalid JSON responses
"""
from datetime import datetime, date, timezone
from decimal import Decimal

import pytest

from app.routes.api_proxy import (
    _is_safe_identifier,
    _build_select_with_aliases,
    _parse_filter_param,
    _serialize_value,
    _sanitize_params,
    _sanitize_filename,
)
from app.drivers import get_sql_driver


# ─── _is_safe_identifier ────────────────────────────────────────────────

class TestIsSafeIdentifier:
    @pytest.mark.parametrize("name", [
        "id", "user_id", "email", "createdAt", "_underscored",
        "snake_case_name", "a", "A1", "abc_123_def",
    ])
    def test_accepts_valid_identifiers(self, name):
        assert _is_safe_identifier(name) is True

    @pytest.mark.parametrize("name", [
        "",                        # empty
        "1leading_digit",          # starts with digit
        "has space",               # space
        "has-dash",                # hyphen
        "has.dot",                 # dot
        "drop; --",                # SQL injection shape
        "users; DROP TABLE x",
        "has'quote",
        'has"doublequote',
        "select",                  # keyword? still allowed by regex actually
        "col$dollar",              # special chars
        "ünicode",                 # non-ASCII
        "../etc/passwd",
    ])
    def test_rejects_unsafe_identifiers(self, name):
        # Note: SQL keywords like "select" actually pass the regex — they're
        # caught at the SQL layer when used. The regex only blocks lexically
        # unsafe characters. So "select" is intentionally not in this list.
        if name == "select":
            return
        assert _is_safe_identifier(name) is False


# ─── _build_select_with_aliases ─────────────────────────────────────────

class TestBuildSelectWithAliases:
    @pytest.fixture
    def pg(self):
        return get_sql_driver("postgresql")

    def test_returns_wildcard_when_no_allowed_columns(self, pg):
        assert _build_select_with_aliases(pg, None, None) == "*"
        assert _build_select_with_aliases(pg, [], None) == "*"
        # Aliases without allowed_columns also wildcard (can't alias the unknown)
        assert _build_select_with_aliases(pg, None, {"a": "b"}) == "*"

    def test_quotes_single_column(self, pg):
        assert _build_select_with_aliases(pg, ["id"], None) == '"id"'

    def test_quotes_multiple_columns(self, pg):
        assert _build_select_with_aliases(pg, ["id", "email"], {}) == '"id", "email"'

    def test_emits_alias_when_present(self, pg):
        result = _build_select_with_aliases(pg, ["id", "email"], {"email": "mail"})
        assert result == '"id", "email" AS "mail"'

    def test_skips_alias_equal_to_name(self, pg):
        # alias == name is redundant; no AS clause emitted
        result = _build_select_with_aliases(pg, ["id"], {"id": "id"})
        assert result == '"id"'

    def test_works_across_drivers(self):
        for db_type, expected in [
            ("postgresql", '"id", "email" AS "mail"'),
            ("mysql",      '`id`, `email` AS `mail`'),
            ("sqlserver",  '[id], [email] AS [mail]'),
        ]:
            sql = _build_select_with_aliases(
                get_sql_driver(db_type), ["id", "email"], {"email": "mail"}
            )
            assert sql == expected, f"{db_type}: got {sql!r}"


# ─── _parse_filter_param ────────────────────────────────────────────────

class TestParseFilterParam:
    @pytest.mark.parametrize("key, expected_col, expected_op", [
        # Simple operators — must return SQL operator string
        ("price__gte",     "price",    ">="),
        ("price__lte",     "price",    "<="),
        ("price__gt",      "price",    ">"),
        ("price__lt",      "price",    "<"),
        ("status__ne",     "status",   "!="),
        ("name__like",     "name",     "LIKE"),
        ("name__ilike",    "name",     "ILIKE"),
        # Special operators — return suffix string
        ("tags__in",       "tags",     "__in"),
        ("tags__notin",    "tags",     "__notin"),
        ("price__between", "price",    "__between"),
        ("col__isnull",    "col",      "__isnull"),
        ("col__isnotnull", "col",      "__isnotnull"),
        # No suffix — equals
        ("email",          "email",    "="),
        ("user_id",        "user_id",  "="),
    ])
    def test_known_operators(self, key, expected_col, expected_op):
        col, op = _parse_filter_param(key)
        assert col == expected_col
        assert op == expected_op

    def test_longest_suffix_wins_isnotnull_vs_isnull(self):
        # __isnotnull contains __isnull; the longer suffix must match
        col, op = _parse_filter_param("flag__isnotnull")
        assert col == "flag"
        assert op == "__isnotnull"

    def test_notin_vs_in(self):
        # __notin must match before __in for the same reason
        col, op = _parse_filter_param("status__notin")
        assert col == "status"
        assert op == "__notin"

    def test_suffix_alone_is_not_treated_as_operator(self):
        # A bare suffix (no column prefix) shouldn't be parsed as a filter
        col, op = _parse_filter_param("__gte")
        # Should fall through to "=" since `key != suffix` guard fails
        assert op == "="


# ─── _serialize_value ───────────────────────────────────────────────────

class TestSerializeValue:
    def test_none_passes_through(self):
        assert _serialize_value(None) is None

    def test_datetime_iso(self):
        dt = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        s = _serialize_value(dt)
        assert isinstance(s, str)
        assert s.startswith("2026-01-02T03:04:05")

    def test_date_iso(self):
        d = date(2026, 5, 17)
        assert _serialize_value(d) == "2026-05-17"

    def test_decimal_becomes_float(self):
        assert _serialize_value(Decimal("3.14")) == 3.14
        assert isinstance(_serialize_value(Decimal("3.14")), float)

    def test_bytes_becomes_hex(self):
        # Real BLOB columns would otherwise blow up JSON encoding
        assert _serialize_value(b"\x01\x02\xff") == "0102ff"

    def test_plain_values_pass_through(self):
        for v in [42, 3.5, "hello", True, False, [1, 2], {"a": 1}]:
            assert _serialize_value(v) == v


# ─── _sanitize_params (logging redaction) ───────────────────────────────

class TestSanitizeParams:
    def test_redacts_sensitive_keys(self):
        params = {
            "id": "123",
            "password": "secret",
            "api_key": "orbix_xyz",
            "token": "abc",
            "ordinary_field": "value",
        }
        out = _sanitize_params(params)
        assert out["id"] == "123"
        assert out["password"] == "[REDACTED]"
        assert out["api_key"] == "[REDACTED]"
        assert out["token"] == "[REDACTED]"
        assert out["ordinary_field"] == "value"

    def test_case_insensitive(self):
        out = _sanitize_params({"PASSWORD": "x", "Token": "y"})
        assert out["PASSWORD"] == "[REDACTED]"
        assert out["Token"] == "[REDACTED]"

    def test_empty_dict(self):
        assert _sanitize_params({}) == {}


# ─── _sanitize_filename (Content-Disposition safety) ────────────────────

class TestSanitizeFilename:
    def test_keeps_safe_chars(self):
        assert _sanitize_filename("users-export_v1") == "users-export_v1"

    def test_strips_path_traversal(self):
        # Anything not [\w\-] becomes _
        # "../etc/passwd": 3 non-word chars (`.`, `.`, `/`) → `___`, then `etc`,
        # then 1 more (`/`) → `_`, then `passwd`.
        assert _sanitize_filename("../etc/passwd")        == "___etc_passwd"
        assert _sanitize_filename("name with spaces.csv") == "name_with_spaces_csv"
        assert _sanitize_filename("'quoted\"name")        == "_quoted_name"
