"""Pure helpers: text, targets, OTP extraction and flood-wait retries."""

from __future__ import annotations

import pytest

from Hack.core import utils


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------
def test_esc_escapes_html():
    assert utils.esc("<b>&</b>") == "&lt;b&gt;&amp;&lt;/b&gt;"
    assert utils.esc(None) == ""


def test_is_http_url():
    assert utils.is_http_url("https://example.com/a.png")
    assert utils.is_http_url("http://example.com")
    assert not utils.is_http_url("ftp://example.com")
    assert not utils.is_http_url("example.com")
    assert not utils.is_http_url(None)


def test_chunk_text_keeps_every_chunk_within_limit():
    text = "\n".join(f"line {index} " + "x" * 50 for index in range(300))
    chunks = utils.chunk_text(text, limit=500)
    assert len(chunks) > 1
    assert all(len(chunk) <= 500 for chunk in chunks)
    assert "line 0" in chunks[0]
    assert "line 299" in chunks[-1]


def test_chunk_text_handles_single_long_line():
    chunks = utils.chunk_text("y" * 1200, limit=500)
    assert [len(chunk) for chunk in chunks] == [500, 500, 200]


def test_chunk_text_empty():
    assert utils.chunk_text("") == []


def test_human_duration():
    assert utils.human_duration(0) == "0s"
    assert utils.human_duration(59) == "59s"
    assert utils.human_duration(90) == "1m 30s"
    assert utils.human_duration(3700) == "1h 1m"
    assert utils.human_duration(90000) == "1d 1h"


# ---------------------------------------------------------------------------
# Target parsing
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw,kind,value",
    [
        ("@apex", "username", "apex"),
        ("apex_channel", "username", "apex_channel"),
        ("https://t.me/apex", "username", "apex"),
        ("t.me/apex", "username", "apex"),
        ("https://t.me/+AbCdEf123", "invite", "AbCdEf123"),
        ("https://t.me/joinchat/AbCdEf123", "invite", "AbCdEf123"),
        ("-1001234567890", "id", -1001234567890),
        ("123456789", "id", 123456789),
        ("https://t.me/c/1234567890/77", "id", -1001234567890),
    ],
)
def test_parse_target(raw, kind, value):
    target = utils.parse_target(raw)
    assert (target.kind, target.value) == (kind, value)


@pytest.mark.parametrize("raw", ["", "   ", "no spaces allowed", "https://example.com/x", None])
def test_parse_target_rejects_garbage(raw):
    with pytest.raises(ValueError):
        utils.parse_target(raw)


# ---------------------------------------------------------------------------
# OTP extraction
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,expected",
    [
        ("Login code: 12345. Do not give this code to anyone.", "12345"),
        ("Your login code is 54321", "54321"),
        ("Code: 987654", "987654"),
        ("12345 is your Telegram code", "12345"),
        ("Hello there", None),
        ("1234", None),
        ("", None),
        (None, None),
    ],
)
def test_extract_otp(text, expected):
    assert utils.extract_otp(text) == expected


# ---------------------------------------------------------------------------
# Flood wait handling
# ---------------------------------------------------------------------------
class FakeFlood(Exception):
    def __init__(self, seconds: int) -> None:
        super().__init__(f"flood {seconds}")
        self.seconds = seconds


def test_flood_wait_seconds_detects_flood_errors():
    assert utils.flood_wait_seconds(FakeFlood(30)) == 30
    assert utils.flood_wait_seconds(ValueError("nope")) is None


def test_paginate():
    assert list(utils.paginate(list(range(5)), 2)) == [[0, 1], [2, 3], [4]]
