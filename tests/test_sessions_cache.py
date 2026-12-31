"""The in-memory session cache."""

from __future__ import annotations

import pytest

from Hack.core import sessions


@pytest.fixture(autouse=True)
def clean_cache(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(sessions, "_now", lambda: clock["now"])
    sessions.clear_all()
    yield clock
    sessions.clear_all()


def test_missing_entry_returns_none(clean_cache):
    assert sessions.get(1) is None
    assert sessions.get(None) is None


def test_set_and_get(clean_cache):
    sessions.set(1, "session-string")
    assert sessions.get(1) == "session-string"
    assert sessions.size() == 1


def test_entry_expires_after_ttl(clean_cache):
    sessions.set(1, "abc")
    clean_cache["now"] += sessions.DEFAULT_TTL - 1
    assert sessions.get(1) == "abc"
    clean_cache["now"] += 2
    assert sessions.get(1) is None
    assert sessions.size() == 0


def test_custom_ttl(clean_cache):
    sessions.set(1, "abc")
    clean_cache["now"] += 30
    assert sessions.get(1, ttl=10) is None


def test_set_refreshes_ttl(clean_cache):
    sessions.set(1, "old")
    clean_cache["now"] += sessions.DEFAULT_TTL - 5
    sessions.set(1, "new")
    clean_cache["now"] += 10
    assert sessions.get(1) == "new"


def test_clear(clean_cache):
    sessions.set(1, "abc")
    sessions.clear(1)
    assert sessions.get(1) is None
    sessions.clear(None)  # must not raise


def test_store_is_bounded(clean_cache, monkeypatch):
    monkeypatch.setattr(sessions, "MAX_ENTRIES", 3)
    for user_id in range(6):
        sessions.set(user_id, f"s{user_id}")
    assert sessions.size() == 3
    assert sessions.get(0) is None
    assert sessions.get(5) == "s5"


def test_empty_session_is_ignored(clean_cache):
    sessions.set(1, "")
    assert sessions.get(1) is None
