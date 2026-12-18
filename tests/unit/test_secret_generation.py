"""
First-boot secret generation must survive concurrent workers.

The app runs two uvicorn workers. Both import config at once on first boot,
so both reach the generator. An earlier version created the file with
O_TRUNC: each worker generated its own keys and the last write won, leaving
the two workers holding DIFFERENT keys. Connections encrypted by one were
undecryptable by the other — the proxy answered "API not found" for a table
it had just published — and after a restart the file matched only one of
them, orphaning everything the loser had encrypted.

These tests pin the property that was broken: whatever happens, every worker
ends up with the same keys as the file on disk.
"""
import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest


@pytest.fixture
def secrets_file(tmp_path, monkeypatch):
    path = tmp_path / "secrets" / "secrets.json"
    monkeypatch.setattr("app.core.config.SECRETS_FILE", path)
    return path


def _fresh_settings():
    from app.core.config import Settings
    return Settings(
        session_secret_key="CHANGE_ME",
        db_encryption_key="CHANGE_ME",
        db_encryption_salt="",
    )


def test_secrets_are_generated_and_persisted(secrets_file):
    s = _fresh_settings()
    assert secrets_file.is_file(), "first boot did not persist its secrets"

    stored = json.loads(secrets_file.read_text())
    assert set(stored) == {
        "session_secret_key", "db_encryption_key", "db_encryption_salt"
    }
    assert all(len(v) >= 32 for v in stored.values())
    assert s.session_secret_key == stored["session_secret_key"]
    assert s.db_encryption_key == stored["db_encryption_key"]


def test_the_file_is_not_readable_by_anyone_else(secrets_file):
    _fresh_settings()
    assert oct(secrets_file.stat().st_mode)[-3:] == "600"


def test_a_secret_set_by_hand_is_never_replaced(secrets_file):
    from app.core.config import Settings
    mine = "a-key-i-chose-myself-that-is-long-enough-to-be-real"
    s = Settings(session_secret_key=mine, db_encryption_key="CHANGE_ME",
                 db_encryption_salt="")
    assert s.session_secret_key == mine
    assert mine not in secrets_file.read_text(), "a hand-set secret was persisted"


def test_concurrent_workers_agree_on_one_set_of_keys(secrets_file):
    """The regression test. Eight racing boots, one set of keys."""
    with ThreadPoolExecutor(max_workers=8) as pool:
        settings = list(pool.map(lambda _: _fresh_settings(), range(8)))

    stored = json.loads(secrets_file.read_text())
    keys = {(s.session_secret_key, s.db_encryption_key) for s in settings}
    assert len(keys) == 1, (
        f"{len(keys)} different key sets across workers — whatever one worker "
        f"encrypts, another cannot decrypt"
    )
    assert keys.pop() == (stored["session_secret_key"], stored["db_encryption_key"]), (
        "the workers are running on keys that are not the ones on disk, so a "
        "restart would orphan everything they encrypted"
    )


def test_nothing_is_generated_when_the_file_cannot_be_written(secrets_file, monkeypatch):
    """An ephemeral key is worse than no key: it orphans data at the restart."""
    def refuse(*a, **k):
        raise OSError(30, "Read-only file system")
    monkeypatch.setattr(os, "open", refuse)

    s = _fresh_settings()
    assert s.session_secret_key == ""
    assert s.db_encryption_key == ""
    assert not secrets_file.exists()
