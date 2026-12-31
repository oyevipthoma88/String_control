"""Action-layer logic that does not need a live Telegram connection."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from Hack.core.errors import sanitize
from Hack.core.session_utils import SessionFormatError
from Hack.functions import func
from session_fixtures import pyrogram_v2, telethon_session


# ---------------------------------------------------------------------------
# Account rendering
# ---------------------------------------------------------------------------
def test_account_render_shows_every_field():
    account = func.Account(
        user_id=42,
        first_name="Ada",
        last_name="Lovelace",
        username="ada",
        phone="15551234567",
        dc_id=2,
        premium=True,
    )
    text = account.render()
    assert "42" in text
    assert "Ada Lovelace" in text
    assert "@ada" in text
    assert "+15551234567" in text
    assert "Datacenter:</b> 2" in text
    assert "Premium:</b> yes" in text


def test_account_render_hides_missing_phone_and_username():
    account = func.Account(user_id=7)
    text = account.render()
    assert "hidden" in text
    assert "none" in text
    assert "Premium:</b> no" in text


def test_account_from_user_handles_missing_attributes():
    account = func.account_from_user(SimpleNamespace(id=9))
    assert account.user_id == 9
    assert account.username == ""
    assert account.phone == ""
    assert account.dc_id is None


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------
def test_convert_telethon_to_pyrogram():
    target, converted = func.convert_session(telethon_session())
    assert target == "pyrogram"
    assert converted and not converted.startswith("1")


def test_convert_pyrogram_to_telethon():
    target, converted = func.convert_session(pyrogram_v2())
    assert target == "telethon"
    assert converted.startswith("1")
    assert converted.endswith("=")


def test_convert_rejects_garbage():
    with pytest.raises(SessionFormatError):
        func.convert_session("not-a-session")


def test_describe_session_reports_datacenter():
    assert "DC 2" in func.describe_session(telethon_session(dc=2))


# ---------------------------------------------------------------------------
# Auth error mapping
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "name,fragment",
    [
        ("AuthKeyDuplicatedError", "no longer usable"),
        ("AuthKeyUnregisteredError", "no longer usable"),
        ("SessionRevokedError", "revoked"),
        ("UserDeactivatedBanError", "deactivated"),
    ],
)
def test_auth_failure_messages(name, fragment):
    exc = type(name, (Exception,), {})("boom")
    assert fragment in (func._auth_failure(exc) or "")


def test_auth_failure_ignores_unrelated_errors():
    assert func._auth_failure(ValueError("nope")) is None


# ---------------------------------------------------------------------------
# Dialog filtering (duplicate-broadcast regression)
# ---------------------------------------------------------------------------
class FakeDialogs:
    def __init__(self, dialogs):
        self._dialogs = dialogs

    def iter_dialogs(self):
        async def generator():
            for dialog in self._dialogs:
                yield dialog

        return generator()


def make_dialog(chat_id, *, group=False, channel=False, user=False):
    return SimpleNamespace(
        id=chat_id, is_group=group, is_channel=channel, is_user=user, entity=chat_id
    )


async def test_dialogs_are_filtered_and_deduplicated(monkeypatch):
    monkeypatch.setattr(func.env, "LOG_GROUP_ID", -100999)
    dialogs = [
        make_dialog(1, group=True, channel=True),  # megagroup: group *and* channel
        make_dialog(2, channel=True),  # broadcast channel
        make_dialog(3, group=True),  # basic group
        make_dialog(4, user=True),  # private chat
        make_dialog(-100999, channel=True),  # log group is never a target
    ]
    client = FakeDialogs(dialogs)

    everything = await func._dialogs(client, groups=True, channels=True, users=True)
    assert [dialog.id for dialog in everything] == [1, 2, 3, 4]

    groups_only = await func._dialogs(client, groups=True, channels=False, users=False)
    assert [dialog.id for dialog in groups_only] == [1, 3]

    channels_only = await func._dialogs(client, groups=False, channels=True, users=False)
    assert [dialog.id for dialog in channels_only] == [2]

    users_only = await func._dialogs(client, groups=False, channels=False, users=True)
    assert [dialog.id for dialog in users_only] == [4]


async def test_megagroup_is_not_selected_twice_for_broadcast_all(monkeypatch):
    monkeypatch.setattr(func.env, "LOG_GROUP_ID", 0)
    client = FakeDialogs([make_dialog(1, group=True, channel=True)])
    selected = await func._dialogs(client, groups=True, channels=True, users=False)
    assert len(selected) == 1


# ---------------------------------------------------------------------------
# Secret redaction (log group safety)
# ---------------------------------------------------------------------------
def test_sanitize_redacts_session_strings():
    raw = telethon_session()
    cleaned = sanitize(f"failed with {raw} while running")
    assert raw not in cleaned
    assert "<redacted-session>" in cleaned


def test_sanitize_clamps_long_messages():
    cleaned = sanitize("x" * 10000)
    assert len(cleaned) <= 3500
