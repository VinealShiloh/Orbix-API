# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Unit tests for session invalidation on a password change.

Before 2026-12-11 `reset_password` deleted every session while
`update_password` deleted none, so the same act — setting a new password — had
two different security outcomes depending on which door the user came in by.
Both now end every session.

API keys are deliberately NOT revoked. A key is a machine credential nobody
types, so a password change says nothing about whether it leaked; revoking one
is irreversible and would break every running integration for a routine
rotation. Several tests below exist to keep a future change from quietly
folding key revocation back into this path.

These tests inspect the SQL each path issues, so they need no live database.
"""
import inspect
import re

import pytest

from app.services.auth_service import AuthService

# `reset_password` became `redeem_recovery_code` in the recovery-code
# sprint, and the CLI added `set_password_directly`. Every path that
# sets a password must still end every session for that account.
PASSWORD_PATHS = ("update_password", "redeem_recovery_code", "set_password_directly")


class FakeConn:
    """Records the SQL text of every statement executed against it."""

    def __init__(self):
        self.statements = []

    def execute(self, stmt, params=None):
        self.statements.append((str(stmt), params or {}))
        return self

    def fetchone(self):
        return None

    def scalar(self):
        return None

    def sql_matching(self, pattern):
        rx = re.compile(pattern, re.I | re.S)
        return [s for s, _ in self.statements if rx.search(s)]


@pytest.fixture
def conn():
    c = FakeConn()
    AuthService._end_all_sessions(c, 7)
    return c


def test_sessions_are_deleted(conn):
    assert conn.sql_matching(r"DELETE\s+FROM\s+user_sessions"), (
        "a password change must end every session for the account"
    )


def test_sessions_are_deleted_for_the_whole_account_not_one_token(conn):
    sql = conn.sql_matching(r"DELETE\s+FROM\s+user_sessions")[0]
    assert "user_id" in sql
    assert "session_token" not in sql, (
        "deleting by token would leave the attacker's other sessions alive"
    )


def test_api_keys_are_left_alone(conn):
    # The deliberate choice: a key is a machine credential, and revoking one
    # cannot be undone. Killing a key is its own action on the keys page.
    assert not conn.sql_matching(r"api_keys"), (
        "a password change must not touch API keys"
    )


def test_nothing_is_revoked(conn):
    assert not conn.sql_matching(r"revoked_at|is_active\s*=\s*false")


def test_every_statement_is_scoped_to_one_user(conn):
    for sql, params in conn.statements:
        assert "user_id = :uid" in sql, f"unscoped statement would hit every account: {sql}"
        assert params.get("uid") == 7


def test_only_one_statement_runs(conn):
    # Ending sessions is the whole job; anything extra is scope that crept in.
    assert len(conn.statements) == 1


@pytest.mark.parametrize("name", PASSWORD_PATHS)
def test_both_password_paths_call_the_same_helper(name):
    # The asymmetry this file exists to prevent: one path invalidating and the
    # other not.
    src = inspect.getsource(getattr(AuthService, name))
    assert "_end_all_sessions" in src, (
        f"{name} does not end sessions; the two paths have drifted"
    )


@pytest.mark.parametrize("name", PASSWORD_PATHS)
def test_neither_path_deletes_sessions_directly(name):
    # A direct DELETE in one path is how the two drifted apart the first time.
    src = inspect.getsource(getattr(AuthService, name))
    assert "DELETE FROM user_sessions" not in src, (
        f"{name} bypasses the shared helper"
    )


@pytest.mark.parametrize("name", PASSWORD_PATHS)
def test_neither_path_revokes_keys(name):
    src = inspect.getsource(getattr(AuthService, name))
    assert "api_keys" not in src, (
        f"{name} revokes API keys; a password change must not break integrations"
    )


def test_account_deletion_still_revokes_keys():
    # The contrast that makes the choice above coherent: deleting an account
    # DOES revoke keys, because the account is going away.
    src = inspect.getsource(AuthService.soft_delete_user)
    assert "api_keys" in src
