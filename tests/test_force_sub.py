"""Force-subscribe channel parsing and gating."""

from __future__ import annotations

import pytest

import env
from Hack.plugins import force_sub


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("@apex", ("username", "apex", "https://t.me/apex")),
        ("apex", ("username", "apex", "https://t.me/apex")),
        ("https://t.me/apex", ("username", "apex", "https://t.me/apex")),
        ("t.me/apex", ("username", "apex", "https://t.me/apex")),
        ("http://t.me/apex/", ("username", "apex", "https://t.me/apex")),
        ("https://t.me/+AbCdEf123", ("invite", "AbCdEf123", "https://t.me/+AbCdEf123")),
        (
            "https://t.me/joinchat/AbCdEf123",
            ("invite", "AbCdEf123", "https://t.me/+AbCdEf123"),
        ),
    ],
)
def test_normalize_accepts_supported_forms(raw, expected):
    assert force_sub._normalize(raw) == expected


@pytest.mark.parametrize(
    "raw", ["", "   ", None, "no spaces", "https://t.me/c/123/4", "https://example.com/x", "@x"]
)
def test_normalize_rejects_invalid_forms(raw):
    assert force_sub._normalize(raw) is None


async def test_no_channels_means_no_gate(monkeypatch):
    monkeypatch.setattr(env, "MUST_JOIN", "")
    monkeypatch.setattr(env, "MUST_JOIN_2", "")
    assert await force_sub.channels() == []
    assert await force_sub.check(12345) == (True, None)


async def test_channels_are_deduplicated(monkeypatch):
    monkeypatch.setattr(env, "MUST_JOIN", "@apex")
    monkeypatch.setattr(env, "MUST_JOIN_2", "https://t.me/apex")
    assert await force_sub.channels() == [("username", "apex", "https://t.me/apex")]


async def test_check_reports_the_missing_channel(monkeypatch):
    monkeypatch.setattr(env, "MUST_JOIN", "@apex")
    monkeypatch.setattr(env, "MUST_JOIN_2", "")

    async def not_a_member(user_id, kind, ident):
        return False

    monkeypatch.setattr(force_sub, "_is_member", not_a_member)
    assert await force_sub.check(1) == (False, "apex")


async def test_private_channels_are_not_verified(monkeypatch):
    monkeypatch.setattr(env, "MUST_JOIN", "https://t.me/+secret")
    monkeypatch.setattr(env, "MUST_JOIN_2", "")

    async def explode(*_args, **_kwargs):  # pragma: no cover - must not run
        raise AssertionError("private channels must not be checked via the API")

    monkeypatch.setattr(force_sub.bot, "get_permissions", explode)
    assert await force_sub.check(1) == (True, None)


def test_join_buttons_include_a_verify_button(monkeypatch):
    rows = force_sub.join_buttons([("username", "apex", "https://t.me/apex")])
    assert len(rows) == 2
    assert rows[-1][0].type.data == b"FS_VERIFY"
