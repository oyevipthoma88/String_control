"""Menu structure, callback registry and shared UI guards."""

from __future__ import annotations

import re
from dataclasses import replace

import pytest

import env
from Hack import helpers
from Hack.helpers import (
    FEATURES,
    HANDLERS,
    KEYBOARD1,
    KEYBOARD2,
    LETTERS,
    _gate,
    btn,
    feature_summary,
    start_buttons,
)
from Hack.plugins import load_plugins
from Hack.plugins.start import _pattern


@pytest.fixture(scope="module", autouse=True)
def plugins_loaded():
    load_plugins()


def _payload(button):
    """Telethon 1.45 stores inline payloads on ``button.type``."""
    return getattr(button.type, "data", None)


def _data(rows):
    return [payload for row in rows for payload in map(_payload, row) if payload is not None]


def test_sixteen_letters_are_documented():
    assert len(LETTERS) == 16
    assert set(FEATURES) == set(LETTERS)


def test_every_letter_has_a_handler():
    assert set(HANDLERS) == set(LETTERS)


def test_handler_registry_points_at_async_callables():
    for letter, handler in HANDLERS.items():
        assert callable(handler), letter


def test_menu_keyboards_only_use_menu_letters():
    data = {value.decode() for value in _data(KEYBOARD1 + KEYBOARD2)}
    assert data == set(LETTERS) | {"NEXT_PAGE", "PREV_PAGE"}


def test_no_duplicate_callback_payloads_in_the_menus():
    payloads = _data(KEYBOARD1 + KEYBOARD2) + _data(start_buttons(True))
    assert len(payloads) == len(set(payloads))


def test_owner_button_is_hidden_for_regular_users():
    assert b"OWNER_OPEN" not in _data(start_buttons(False))
    assert b"OWNER_OPEN" in _data(start_buttons(True))


def test_btn_without_style_still_builds():
    button = btn("x", "DATA")
    assert _payload(button) == b"DATA"


def test_gate_blocks_disabled_letters(monkeypatch):
    monkeypatch.setattr(env, "DISABLED", ["C", "J"])
    assert _gate(1, "C") is not None
    assert _gate(1, "A") is None
    assert _gate(1, None) is None


def test_feature_summary_mentions_disabled_modules(monkeypatch):
    monkeypatch.setattr(env, "DISABLED", ["J"])
    summary = feature_summary()
    assert "<b>J</b>" in summary
    assert "disabled" in summary


@pytest.mark.parametrize(
    "command,text,matches",
    [
        ("start", "/start", True),
        ("start", "/start@apex_bot", True),
        ("start", "/start extra", True),
        ("start", "/starter", False),
        ("start", "/session", False),
        ("session", "/session", True),
        ("session", "/session clear", True),
        ("convert", "/convert", True),
        ("convert", "/converter", False),
    ],
)
def test_command_patterns_are_anchored(command, text, matches):
    assert bool(re.match(_pattern(command), text)) is matches


def test_divider_is_exported():
    assert helpers.DIV


# ---------------------------------------------------------------------------
# Callback decorator guard rails
# ---------------------------------------------------------------------------
class FakeEvent:
    def __init__(self, user_id: int = 5) -> None:
        self.sender_id = user_id
        self.answers: list[tuple[str | None, bool]] = []
        self.replies: list[str] = []
        self.deleted = False

    async def answer(self, text=None, alert=False):
        self.answers.append((text, alert))

    async def reply(self, text, **_kwargs):
        self.replies.append(text)

    async def get_sender(self):
        return None

    async def delete(self):
        self.deleted = True


def _isolate(monkeypatch):
    monkeypatch.setattr(helpers, "HANDLERS", dict(HANDLERS))
    monkeypatch.setattr(helpers.bot, "add_event_handler", lambda *a, **k: None)


async def test_successful_callback_sends_no_error(monkeypatch):
    """Regression: the old decorator replied with an error after every success."""
    _isolate(monkeypatch)
    handled = []

    @helpers.on_callback("AA")
    async def handler(event):
        handled.append(True)

    event = FakeEvent()
    await handler(event)
    assert handled == [True]
    assert event.replies == []
    assert event.answers == [(None, False)]


async def test_disabled_letter_is_blocked_with_an_alert(monkeypatch):
    _isolate(monkeypatch)
    monkeypatch.setattr(env, "DISABLED", ["Z"])
    handled = []

    @helpers.on_callback("Z")
    async def handler(event):
        handled.append(True)

    event = FakeEvent()
    await handler(event)
    assert handled == []
    assert event.answers and event.answers[0][1] is True
    assert "disabled" in (event.answers[0][0] or "")


async def test_force_sub_gate_blocks_before_acknowledging(monkeypatch):
    _isolate(monkeypatch)

    async def not_joined(_uid):
        return False, "apex"

    monkeypatch.setattr(helpers, "_force_sub_ok", not_joined)
    handled = []

    @helpers.on_callback("AB")
    async def handler(event):
        handled.append(True)

    event = FakeEvent()
    await handler(event)
    assert handled == []
    assert event.answers[0] == ("🔒 Join apex first", True)


async def test_owners_bypass_the_force_sub_gate(monkeypatch):
    _isolate(monkeypatch)
    monkeypatch.setattr(env, "CONFIG", replace(env.CONFIG, sudoers=frozenset({5})))

    async def boom(_uid):  # pragma: no cover - must not run
        raise AssertionError("owners should not be gated")

    monkeypatch.setattr(helpers, "_force_sub_ok", boom)
    handled = []

    @helpers.on_callback("AC")
    async def handler(event):
        handled.append(True)

    await handler(FakeEvent(user_id=5))
    assert handled == [True]


async def test_verify_button_escapes_the_force_sub_gate(monkeypatch):
    from Hack.plugins import force_sub
    from Hack.plugins import start as start_module

    async def always_blocked(_uid):  # used by the decorator gate
        return False, "apex"

    monkeypatch.setattr(helpers, "_force_sub_ok", always_blocked)
    monkeypatch.setattr(force_sub, "check", lambda uid: _true_check())

    shown = {}

    async def fake_show_start(uid, sender=None):
        shown["uid"] = uid

    monkeypatch.setattr(start_module, "show_start", fake_show_start)

    event = FakeEvent()
    await force_sub.verify(event)
    assert shown == {"uid": 5}
    assert ("✅ Verified", False) in event.answers


async def _true_check():
    return True, None


def test_image_magic_byte_detection():
    assert helpers._looks_like_image(b"\xff\xd8\xff\xe0" + b"0" * 20)
    assert helpers._looks_like_image(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    assert not helpers._looks_like_image(b"<html>nope</html>")
    assert not helpers._looks_like_image(b"")
