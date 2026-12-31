"""Small pure helpers shared by the plugins.

Everything in this module is side-effect free and unit tested.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

T = TypeVar("T")

DIVIDER = "━━━━━━━━━━━━━━━"
MAX_MESSAGE = 4096
SAFE_MESSAGE = 3800

_INVITE_RE = re.compile(r"(?:https?://)?t\.me/(?:joinchat/|\+)([A-Za-z0-9_-]+)")
_PRIVATE_LINK_RE = re.compile(r"(?:https?://)?t\.me/c/(\d+)(?:/\d+)?")
_PUBLIC_LINK_RE = re.compile(r"(?:https?://)?t\.me/([A-Za-z0-9_]{3,64})")
_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")
_NUMERIC_RE = re.compile(r"^-?\d+$")
_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)
_OTP_CONTEXT_RE = re.compile(
    r"(?:login\s*code|code|otp|verification\s*code|passcode)[^0-9]{0,15}(\d{4,6})",
    re.IGNORECASE,
)
_OTP_PLAIN_RE = re.compile(r"(?<!\d)(\d{5,6})(?!\d)")


def esc(value: Any) -> str:
    """Escape user supplied text for Telegram's HTML parse mode."""
    return html.escape("" if value is None else str(value), quote=False)


def is_http_url(value: object) -> bool:
    return isinstance(value, str) and bool(_URL_RE.match(value.strip()))


def chunk_text(text: str, limit: int = SAFE_MESSAGE) -> list[str]:
    """Split ``text`` into chunks that fit in a Telegram message."""
    text = text or ""
    if len(text) <= limit:
        return [text] if text else []
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append("".join(current))
                current, size = [], 0
            chunks.append(line[:limit])
            line = line[limit:]
        if size + len(line) > limit:
            chunks.append("".join(current).rstrip())
            current, size = [], 0
        current.append(line)
        size += len(line)
    if current:
        chunks.append("".join(current).rstrip())
    return chunks


def human_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {seconds}s"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {minutes}m"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h"


@dataclass(frozen=True)
class Target:
    """A chat/peer reference parsed from user input."""

    kind: str  # "id" | "username" | "invite" | "private-link"
    value: Any

    def __str__(self) -> str:  # pragma: no cover - convenience only
        return str(self.value)


def parse_target(raw: object) -> Target:
    """Turn user input into a peer reference.

    Accepts numeric ids (``-1001234``), usernames (``@name`` / ``name``),
    public links (``t.me/name``), invite links (``t.me/+hash``) and private
    message links (``t.me/c/1234/5`` -> ``-1001234``).
    """
    if not isinstance(raw, str):
        raise ValueError("send a username, id or link")
    text = raw.strip()
    if not text:
        raise ValueError("send a username, id or link")

    if match := _INVITE_RE.match(text):
        return Target("invite", match.group(1))
    if match := _PRIVATE_LINK_RE.match(text):
        return Target("id", int(f"-100{match.group(1)}"))
    if match := _PUBLIC_LINK_RE.match(text):
        return Target("username", match.group(1))

    text = text.lstrip("@")
    if _NUMERIC_RE.match(text):
        return Target("id", int(text))
    if _USERNAME_RE.match(text):
        return Target("username", text)
    raise ValueError("send a username, numeric id or t.me link")


def extract_otp(text: object) -> str | None:
    """Return the login/OTP code contained in a Telegram service message."""
    if not isinstance(text, str) or not text:
        return None
    for pattern in (_OTP_CONTEXT_RE, _OTP_PLAIN_RE):
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


def flood_wait_seconds(exc: BaseException) -> int | None:
    """Return Telegram's flood-wait in seconds for flood errors, else ``None``."""
    seconds = getattr(exc, "seconds", None)
    if isinstance(seconds, int) and "flood" in type(exc).__name__.lower():
        return seconds
    return None


def paginate(items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for index in range(0, len(items), size):
        yield items[index : index + size]
