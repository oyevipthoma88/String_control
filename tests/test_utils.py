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
        # 5 digit codes (legacy) and 6 digit codes (current Telegram)
        ("Login code: 12345. Do not give this code to anyone.", "12345"),
        ("Your login code is 54321", "54321"),
        ("Login code: 123456", "123456"),
        ("Your login code: 654321\n\nIf you did not request this code, ignore it.", "654321"),
        ("123456 is your Telegram code.", "123456"),
        ("Telegram code: 987654.", "987654"),
        ("Code: 98765", "98765"),
        # localized messages without an English keyword still work
        ("\u041a\u043e\u0434 \u0434\u043b\u044f \u0432\u0445\u043e\u0434\u0430: 123456", "123456"),
        ("\u0932\u0949\u0917\u093f\u0928 \u0915\u094b\u0921: 123456", "123456"),
        # grouped digits as some clients render them
        ("Login code: 123 456. Do not give this code to anyone.", "123456"),
        ("Login code: 12 34 56", "123456"),
        ("Login code: 123\u00a0456", "123456"),
        ("Login code: 123-456", "123456"),
        ("Login code: 4 8 1 9 2 0", "481920"),
        ("Your code is 4.8.1.9.2.0", "481920"),
        ("Login code: 48-19-20", "481920"),
        # invisible separators Telegram/clients can insert between digits
        ("Login code: 5\u20631\u20633\u20634\u20632\u20635", "513425"),
        # an IPv4 address is six digits once dots are dropped - never a code
        ("New login from 5.19.71.3 at 18:31", None),
        ("New login from 51.97.13.5", None),
        ("Login code: 5\u00ad1\u00ad3\u00ad4\u00ad2\u00ad5", "513425"),
        ("Login code: 5\u00b71\u00b73\u00b74\u00b72\u00b75", "513425"),
        ("Login code: 5\u20601\u20603\u20604\u20602\u20605", "513425"),
        # non-ASCII digits and zero-width separators
        ("Login code: \u0661\u0662\u0663\u0664\u0665\u0666", "123456"),
        ("Login code: \u06f1\u06f2\u06f3\u06f4\u06f5\u06f6", "123456"),
        ("Login code: \u0967\u0968\u0969\u096a\u096b\u096c", "123456"),
        ("Login code: 123\u200b456", "123456"),
        # nothing to extract
        ("Hello there", None),
        ("1234", None),
        ("", None),
        (None, None),
        ("Your login code: 1234567", None),
        ("Call +1 555 123 4567 now", None),
    ],
)
def test_extract_otp(text, expected):
    assert utils.extract_otp(text) == expected


def test_strict_otp_needs_a_code_keyword():
    assert utils.strict_otp("Login code: 271233. Do not give this code to anyone") == "271233"
    assert utils.strict_otp("Your verification code is 271233") == "271233"
    assert utils.strict_otp("Your code: 271233") == "271233"
    assert utils.strict_otp("New login from 5.19.71.3 at 18:31") is None
    assert utils.strict_otp("Security notice: session id 768194 ended") is None
    assert utils.strict_otp(None) is None


def test_extract_otp_of_the_current_telegram_message():
    message = (
        "Login code: 513425. Do not give this code to anyone, even if they say "
        "they are from Telegram!\n\n"
        "\u2757\ufe0fThis code can be used to log in to your Telegram account. "
        "We never ask it for anything else.\n\n"
        "If you didn't request this code by trying to log in on another device, "
        "simply ignore this message."
    )
    assert utils.extract_otp(message) == "513425"


def test_entity_texts_slices_utf16_offsets():
    class Entity:
        def __init__(self, offset, length):
            self.offset, self.length = offset, length

    text = "Login code: 513425. Do not share"
    assert utils.entity_texts(text, [Entity(12, 6)]) == ["513425"]
    # an emoji before the code shifts offsets by two UTF-16 units
    text = "\U0001f512 Login code: 513425"
    assert utils.entity_texts(text, [Entity(15, 6)]) == ["513425"]
    assert utils.entity_texts(text, [Entity(0, 2)]) == ["\U0001f512"]
    assert utils.entity_texts(text, [Entity(0, 0), None, "bad"]) == []
    assert utils.entity_texts("", [Entity(0, 2)]) == []
    assert utils.entity_texts(text, None) == []


def test_spaced_digits_renders_readable_code():
    assert utils.spaced_digits("513425") == "5 1 3 4 2 5"
    assert utils.spaced_digits(None) == ""
    assert utils.spaced_digits("code 513425") == "5 1 3 4 2 5"


def test_relative_time_and_minutes_since():
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    assert utils.minutes_since(now - timedelta(seconds=30), now) == 0.5
    assert utils.minutes_since(now + timedelta(minutes=5), now) == 0.0
    assert utils.minutes_since("nope", now) is None

    assert utils.relative_time(now, now) == "just now"
    assert utils.relative_time(now - timedelta(minutes=2), now) == "2 min ago"
    assert utils.relative_time(now - timedelta(hours=3), now) == "3 h ago"
    assert utils.relative_time(now - timedelta(days=4), now) == "4 d ago"
    assert utils.relative_time(now - timedelta(days=90), now) == "2025-10-03"
    assert utils.relative_time(None) == "unknown time"


def test_mask_digits_keeps_shape_only():
    assert utils.mask_digits("Login code: 481920") == "Login code: ######"
    assert utils.mask_digits(None) == ""
    assert utils.mask_digits("a\n\n  b 123") == "a b ###"


def test_normalize_digits_folds_and_compacts():
    assert utils.normalize_digits("\u0661\u0662\u0663") == "123"
    assert utils.normalize_digits("123 456") == "123456"
    assert utils.normalize_digits("1 555 123 4567") == "1 555 123 4567"
    assert utils.normalize_digits(None) == ""


def test_extract_otp_of_a_real_six_digit_message():
    message = (
        "Login code: 481920. Do not give this code to anyone, even if they say "
        "they are from Telegram!\n\nIf you didn't request this code, you can "
        "ignore this message. Someone might have typed your phone number incorrectly."
    )
    assert utils.extract_otp(message) == "481920"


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
