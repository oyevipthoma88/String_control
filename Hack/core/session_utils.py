"""Telethon / Pyrogram string-session parsing, validation and conversion.

The wire formats are defined by the libraries themselves:

* Telethon: ``"1"`` + urlsafe-base64 of ``>B{4,16}sH256s``
  (dc id, packed ip, port, auth key) - 263 bytes for IPv4, 275 for IPv6.
* Pyrogram v1: urlsafe-base64 of ``>B?256sI?`` / ``>B?256sQ?`` (263/267 bytes).
* Pyrogram v2: urlsafe-base64 of ``>BI?256sQ?`` (271 bytes).
* Pyrogram forks: 290/294/322/326 byte variants that prepend an extra byte
  (and optionally a CRC).

Pyrogram strips ``=`` padding, Telethon keeps it, pasted strings often contain
newlines or use the standard base64 alphabet, so decoding is defensive.
"""

from __future__ import annotations

import base64
import ipaddress
import re
import struct
from dataclasses import dataclass, field

TL_VERSION = "1"
_TL_FORMAT = ">B{}sH256s"
TL_IPV4_BODY = 263
TL_IPV6_BODY = 275

AUTH_KEY_SIZE = 256

#: Production DC addresses (https://core.telegram.org/api/datacenter).
DC_ADDRESSES: dict[int, tuple[str, int]] = {
    1: ("149.154.175.53", 443),
    2: ("149.154.167.51", 443),
    3: ("149.154.175.100", 443),
    4: ("149.154.167.91", 443),
    5: ("91.108.56.130", 443),
    203: ("91.105.192.100", 443),
}

#: Body length -> (dc offset, auth key offset, layout name)
PYROGRAM_LAYOUTS: dict[int, tuple[int, int, str]] = {
    263: (0, 2, "pyrogram-v1-32"),
    267: (0, 2, "pyrogram-v1-64"),
    271: (0, 6, "pyrogram-v2"),
    290: (1, 7, "pyrogram-fork-16"),
    294: (1, 7, "pyrogram-fork-16-crc"),
    322: (1, 7, "pyrogram-fork-48"),
    326: (1, 7, "pyrogram-fork-48-crc"),
}

_SESSION_CHARS = re.compile(r"^[A-Za-z0-9_\-+/=\s]+$")
_QUOTES = "`'\""


class SessionFormatError(ValueError):
    """Raised when a string is not a usable Telegram session string."""


@dataclass(frozen=True)
class SessionInfo:
    """Result of parsing a session string."""

    fmt: str
    dc_id: int
    server: str
    port: int
    auth_key: bytes = field(repr=False)
    layout: str = ""
    body_len: int = 0

    @property
    def masked(self) -> str:
        key = self.auth_key
        return f"{key[:4].hex()}…{key[-4:].hex()}"

    def describe(self) -> str:
        return (
            f"{self.fmt} ({self.layout or self.fmt})\n"
            f"DC {self.dc_id} · {self.server}:{self.port}\n"
            f"auth key {len(self.auth_key)} bytes · {self.masked}"
        )


def normalize(raw: object) -> str:
    """Strip whitespace, quotes and markdown fences around a pasted string."""
    if not isinstance(raw, str):
        raise SessionFormatError("session must be text")
    text = raw.strip().strip(_QUOTES).strip()
    text = re.sub(r"\s+", "", text)
    if text.startswith("```"):
        text = text.strip("`")
    return text


def _b64decode(value: str) -> bytes:
    """Decode urlsafe or standard base64, tolerating missing padding."""
    value = value.strip()
    if not value:
        raise SessionFormatError("empty session body")
    if not _SESSION_CHARS.match(value):
        raise SessionFormatError("session contains non-base64 characters")
    value = value.replace("-", "+").replace("_", "/")
    value += "=" * (-len(value) % 4)
    try:
        return base64.b64decode(value, validate=True)
    except Exception as exc:  # binascii.Error and friends
        raise SessionFormatError("session is not valid base64") from exc


def _b64encode(body: bytes, *, pad: bool) -> str:
    encoded = base64.urlsafe_b64encode(body).decode("ascii")
    return encoded if pad else encoded.rstrip("=")


def _validate_dc(dc_id: int, *, allow_unknown: bool = False) -> None:
    if dc_id in DC_ADDRESSES:
        return
    if allow_unknown and 1 <= dc_id <= 999:
        return
    raise SessionFormatError(f"unknown datacenter id {dc_id!r} in session")


def _validate_key(key: bytes) -> None:
    if len(key) != AUTH_KEY_SIZE:
        raise SessionFormatError(f"auth key must be {AUTH_KEY_SIZE} bytes, got {len(key)}")
    if not any(key):
        raise SessionFormatError("auth key is empty")


def parse_telethon(text: str) -> SessionInfo:
    """Parse a Telethon string session."""
    if not text.startswith(TL_VERSION):
        raise SessionFormatError("telethon sessions start with '1'")
    body = _b64decode(text[1:])
    if len(body) == TL_IPV4_BODY:
        ip_len = 4
    elif len(body) == TL_IPV6_BODY:
        ip_len = 16
    else:
        raise SessionFormatError(
            f"unexpected telethon body length {len(body)} (expected {TL_IPV4_BODY} or {TL_IPV6_BODY})"
        )
    dc_id, ip, port, key = struct.unpack(_TL_FORMAT.format(ip_len), body)
    _validate_dc(dc_id, allow_unknown=False)
    _validate_key(key)
    if not 0 < port <= 65535:
        raise SessionFormatError(f"invalid port {port!r} in session")
    return SessionInfo(
        fmt="telethon",
        dc_id=dc_id,
        server=ipaddress.ip_address(ip).compressed,
        port=port,
        auth_key=key,
        layout=f"telethon-ipv{ip_len}",
        body_len=len(body),
    )


def parse_pyrogram(text: str) -> SessionInfo:
    """Parse a Pyrogram (v1/v2/fork) string session."""
    body = _b64decode(text)
    layout = PYROGRAM_LAYOUTS.get(len(body))
    if layout is None:
        raise SessionFormatError(
            f"unexpected pyrogram body length {len(body)} "
            f"(known: {', '.join(str(n) for n in sorted(PYROGRAM_LAYOUTS))})"
        )
    dc_offset, key_offset, name = layout
    candidates = [body[dc_offset], body[0]]
    dc_id = next((dc for dc in candidates if dc in DC_ADDRESSES), None)
    if dc_id is None:
        raise SessionFormatError(f"unknown datacenter id in session (bytes {candidates!r})")
    key = body[key_offset : key_offset + AUTH_KEY_SIZE]
    _validate_key(key)
    server, port = DC_ADDRESSES[dc_id]
    return SessionInfo(
        fmt="pyrogram",
        dc_id=dc_id,
        server=server,
        port=port,
        auth_key=key,
        layout=name,
        body_len=len(body),
    )


def detect_format(raw: object) -> str:
    """Return ``"telethon"``, ``"pyrogram"`` or ``"unknown"`` without raising."""
    try:
        text = normalize(raw)
    except SessionFormatError:
        return "unknown"
    if not text:
        return "unknown"
    if text.startswith(TL_VERSION):
        try:
            parse_telethon(text)
            return "telethon"
        except SessionFormatError:
            return "unknown"
    try:
        parse_pyrogram(text)
        return "pyrogram"
    except SessionFormatError:
        return "unknown"


def inspect_session(raw: object) -> SessionInfo:
    """Parse either format, raising :class:`SessionFormatError` when unusable."""
    text = normalize(raw)
    if len(text) < 80:
        raise SessionFormatError("session is too short - paste the full string")
    if len(text) > 4096:
        raise SessionFormatError("session is too long - did you paste extra text?")
    if text.startswith(TL_VERSION):
        try:
            return parse_telethon(text)
        except SessionFormatError as exc:
            raise SessionFormatError(f"invalid Telethon session: {exc}") from exc
    try:
        return parse_pyrogram(text)
    except SessionFormatError as exc:
        raise SessionFormatError(
            "unrecognised session string - expected a Telethon ('1...') "
            f"or Pyrogram (base64url) session ({exc})"
        ) from exc


def is_session_like(raw: object) -> bool:
    """Cheap, network-free check used to decide whether to inspect a message."""
    if not isinstance(raw, str):
        return False
    text = re.sub(r"\s+", "", raw)
    if not 80 <= len(text) <= 4096:
        return False
    try:
        inspect_session(text)
    except SessionFormatError:
        return False
    return True


def pyrogram_to_telethon(raw: object) -> str:
    """Convert a Pyrogram session string into a Telethon one."""
    info = inspect_session(raw)
    if info.fmt == "telethon":
        return normalize(raw)
    if info.dc_id not in DC_ADDRESSES:
        raise SessionFormatError(f"cannot map datacenter {info.dc_id} to an IP address")
    server, port = DC_ADDRESSES[info.dc_id]
    packed_ip = ipaddress.ip_address(server).packed
    body = struct.pack(
        _TL_FORMAT.format(len(packed_ip)),
        info.dc_id,
        packed_ip,
        port,
        info.auth_key,
    )
    return TL_VERSION + _b64encode(body, pad=True)


def telethon_to_pyrogram(
    raw: object,
    api_id: int,
    *,
    user_id: int = 0,
    test_mode: bool = False,
    is_bot: bool = False,
) -> str:
    """Convert a Telethon session string into a Pyrogram v2 session string."""
    info = inspect_session(raw)
    if not api_id:
        raise SessionFormatError("api_id is required to build a Pyrogram session")
    body = struct.pack(
        ">BI?256sQ?",
        info.dc_id,
        int(api_id),
        bool(test_mode),
        info.auth_key,
        int(user_id),
        bool(is_bot),
    )
    return _b64encode(body, pad=False)


def to_telethon(raw: object) -> str:
    """Return a Telethon compatible string for either input format."""
    info = inspect_session(raw)
    return normalize(raw) if info.fmt == "telethon" else pyrogram_to_telethon(raw)


def to_pyrogram(raw: object, api_id: int, **kwargs) -> str:
    """Return a Pyrogram v2 string for either input format."""
    info = inspect_session(raw)
    if info.fmt == "pyrogram":
        return normalize(raw)
    return telethon_to_pyrogram(raw, api_id, **kwargs)


def mask(raw: object, head: int = 6, tail: int = 6) -> str:
    """Return a short, non-reversible-looking preview of a session string."""
    try:
        text = normalize(raw)
    except SessionFormatError:
        return "—"
    if len(text) <= head + tail:
        return "…"
    return f"{text[:head]}…{text[-tail:]}"
