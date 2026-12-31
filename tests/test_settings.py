"""Settings cache behaviour without a database (the documented fallback)."""

from __future__ import annotations

import pytest

from Hack.database import settings


@pytest.fixture(autouse=True)
def clean_settings():
    settings.invalidate()
    yield
    settings.invalidate()


def test_defaults_are_returned_without_a_database():
    assert settings._collection() is None
    assert settings.DEFAULTS["MAINTENANCE"] == "off"


async def test_get_returns_defaults():
    assert await settings.get("START_TEXT") == ""
    assert await settings.get("MAINTENANCE") == "off"
    assert await settings.get("UNKNOWN", "fallback") == "fallback"


async def test_maintenance_flag_is_boolean():
    assert await settings.get_bool("MAINTENANCE") is False
    await settings.set("MAINTENANCE", "on")
    assert await settings.get_bool("MAINTENANCE") is True
    await settings.set("MAINTENANCE", "off")
    assert await settings.get_bool("MAINTENANCE") is False


async def test_set_and_reset_invalidate_the_cache():
    await settings.set("START_TEXT", "<b>hello</b>")
    assert await settings.get("START_TEXT") == "<b>hello</b>"

    await settings.reset("START_TEXT")
    assert await settings.get("START_TEXT") == ""


async def test_all_includes_defaults_and_overrides():
    await settings.set("SUPPORT", "https://t.me/apex")
    values = await settings.all()
    assert values["SUPPORT"] == "https://t.me/apex"
    for key in settings.DEFAULTS:
        assert key in values


async def test_cache_is_used_until_ttl_expires(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(settings.time, "monotonic", lambda: clock["now"])
    settings.invalidate()

    await settings.get("START_PIC")  # populate cache
    await settings.set("START_PIC", "https://example.com/a.png")
    assert await settings.get("START_PIC") == "https://example.com/a.png"

    clock["now"] += settings.CACHE_TTL + 1
    # No database, so the source of truth is the default again.
    assert await settings.get("START_PIC") == ""
