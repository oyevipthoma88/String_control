"""String session parsing/conversion, cross-checked against Telethon itself."""

from __future__ import annotations

import base64
import ipaddress
import struct

import pytest
from telethon.sessions import StringSession

from Hack.core import session_utils as su
from session_fixtures import API_ID, AUTH_KEY, pyrogram_v2, telethon_session


def pyrogram_v1(dc: int = 4, bits: int = 64, user_id: int = 777) -> str:
    fmt = ">B?256sQ?" if bits == 64 else ">B?256sI?"
    body = struct.pack(fmt, dc, False, AUTH_KEY, user_id, False)
    return base64.urlsafe_b64encode(body).decode().rstrip("=")


# ---------------------------------------------------------------------------
# Telethon
# ---------------------------------------------------------------------------
def test_parse_telethon_ipv4():
    info = su.parse_telethon(telethon_session())
    assert info.fmt == "telethon"
    assert info.dc_id == 2
    assert info.server == "149.154.167.51"
    assert info.port == 443
    assert info.auth_key == AUTH_KEY
    assert info.body_len == su.TL_IPV4_BODY


def test_parse_telethon_ipv6():
    info = su.parse_telethon(telethon_session(dc=2, ip="2001:b28:f23d:f001::a"))
    assert info.body_len == su.TL_IPV6_BODY
    assert info.server == "2001:b28:f23d:f001::a"


def test_telethon_string_is_accepted_by_telethon_itself():
    raw = telethon_session(dc=4, ip="149.154.167.91")
    session = StringSession(raw)
    assert session.dc_id == 4
    assert session.server_address == "149.154.167.91"
    assert session.port == 443
    assert session.auth_key.key == AUTH_KEY


def test_telethon_passthrough():
    raw = telethon_session()
    assert su.to_telethon(raw) == raw
    assert su.detect_format(raw) == "telethon"


# ---------------------------------------------------------------------------
# Pyrogram -> Telethon
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "factory,dc",
    [(pyrogram_v2, 2), (lambda: pyrogram_v1(bits=64), 4), (lambda: pyrogram_v1(bits=32), 4)],
)
def test_pyrogram_variants_convert_to_a_loadable_telethon_session(factory, dc):
    raw = factory()
    assert su.detect_format(raw) == "pyrogram"

    converted = su.pyrogram_to_telethon(raw)
    session = StringSession(converted)  # the real Telethon parser
    assert session.dc_id == dc
    assert session.auth_key.key == AUTH_KEY
    assert session.port == 443
    assert session.server_address == su.DC_ADDRESSES[dc][0]


def test_pyrogram_to_telethon_keeps_padding_for_telethon():
    converted = su.pyrogram_to_telethon(pyrogram_v2())
    assert converted.endswith("=")
    assert len(converted[1:]) == 352  # 263 byte body -> 352 base64 chars


def test_round_trip_telethon_pyrogram_telethon():
    original = telethon_session(dc=5)
    as_pyrogram = su.telethon_to_pyrogram(original, API_ID)
    assert not as_pyrogram.endswith("=")
    assert su.detect_format(as_pyrogram) == "pyrogram"
    back = su.to_telethon(as_pyrogram)
    assert StringSession(back).auth_key.key == AUTH_KEY
    assert StringSession(back).dc_id == 5


def test_to_pyrogram_of_pyrogram_is_identity():
    raw = pyrogram_v2()
    assert su.to_pyrogram(raw, API_ID) == raw


def test_standard_base64_alphabet_is_accepted():
    raw = telethon_session()
    body = raw[1:].replace("-", "+").replace("_", "/")
    assert su.detect_format("1" + body) == "telethon"


def test_missing_padding_is_accepted():
    raw = pyrogram_v2()
    assert su.inspect_session(raw.rstrip("=")).fmt == "pyrogram"


def test_whitespace_quotes_and_backticks_are_stripped():
    raw = telethon_session()
    messy = f"```\n  {raw[:100]}\n{raw[100:]}  \n```"
    assert su.normalize(messy) == raw
    assert su.detect_format(messy) == "telethon"


# ---------------------------------------------------------------------------
# Rejections
# ---------------------------------------------------------------------------
def test_short_garbage_is_rejected():
    with pytest.raises(su.SessionFormatError):
        su.inspect_session("hello")
    with pytest.raises(su.SessionFormatError):
        su.inspect_session("")


def test_wrong_body_length_is_rejected():
    body = base64.urlsafe_b64decode(telethon_session()[1:])[:200]
    bogus = "1" + base64.urlsafe_b64encode(body).decode()
    with pytest.raises(su.SessionFormatError):
        su.inspect_session(bogus)


def test_zero_auth_key_is_rejected():
    packed = ipaddress.ip_address("149.154.167.51").packed
    body = struct.pack(">B4sH256s", 2, packed, 443, bytes(256))
    with pytest.raises(su.SessionFormatError):
        su.parse_telethon("1" + base64.urlsafe_b64encode(body).decode())


def test_unknown_datacenter_is_rejected():
    with pytest.raises(su.SessionFormatError):
        su.parse_telethon(telethon_session(dc=9))
    with pytest.raises(su.SessionFormatError):
        su.parse_pyrogram(pyrogram_v2(dc=9))


def test_non_base64_is_rejected():
    with pytest.raises(su.SessionFormatError):
        su.inspect_session("!" * 120)


def test_detect_format_unknown():
    assert su.detect_format("not a session") == "unknown"
    assert su.detect_format(None) == "unknown"


def test_is_session_like():
    assert su.is_session_like(telethon_session())
    assert su.is_session_like(pyrogram_v1(bits=32))
    assert not su.is_session_like("x" * 400)
    assert not su.is_session_like("short")


def test_mask_does_not_reveal_the_key():
    raw = telethon_session()
    masked = su.mask(raw)
    assert masked.startswith(raw[:6])
    assert masked.endswith(raw[-6:])
    assert len(masked) < len(raw)


def test_describe_mentions_datacenter_and_format():
    description = su.inspect_session(telethon_session(dc=3)).describe()
    assert "DC 3" in description
    assert "telethon" in description


def test_dc_address_table_matches_telegram_prod():
    assert su.DC_ADDRESSES == {
        1: ("149.154.175.53", 443),
        2: ("149.154.167.51", 443),
        3: ("149.154.175.100", 443),
        4: ("149.154.167.91", 443),
        5: ("91.108.56.130", 443),
        203: ("91.105.192.100", 443),
    }
