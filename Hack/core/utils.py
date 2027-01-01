"""Small pure helpers shared by the plugins.

Everything in this module is side-effect free and unit tested.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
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
# Telegram login codes are 5 or 6 digits. Codes can arrive with unicode digits,
# zero-width characters or grouped as "123 456", so every candidate string is
# normalised before matching.
_DIGIT_TRANSLATION = str.maketrans(
    {
        # Arabic-Indic
        "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
        "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
        # Extended Arabic-Indic (Persian)
        "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
        "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
        # Devanagari
        "०": "0", "१": "1", "२": "2", "३": "3", "४": "4",
        "५": "5", "६": "6", "७": "7", "८": "8", "९": "9",
        # Bengali
        "০": "0", "১": "1", "২": "2", "৩": "3", "৪": "4",
        "৫": "5", "৬": "6", "৭": "7", "৮": "8", "৯": "9",
    }
)
_ZERO_WIDTH_RE = re.compile(
    r"[\u00ad\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]"
)
_GROUPED_DIGITS_RE = re.compile(
    r"(?<!\d)(\d{1,3}(?:[ \u00a0\u202f\u2011\-\u2010-\u2015]\d{1,3}){1,3})(?!\d)"
)

# Words that introduce a login code. Telegram localises the service message, so
# "Код для входа: 513425" must be anchored as well as "Login code: 513425" - a
# newer code in another language must never lose to an older English one.
_CODE_KEYWORDS = (
    r"login\s*code|log[\s-]*in\s*code|verification\s*code|security\s*code|"
    r"confirmation\s*code|one[\s-]*time\s*(?:code|password)|passcode|otp|code|"
    # Russian / Ukrainian
    r"код(?:\s+(?:для\s+входа|подтверждения|входа|безопасности))?|"
    # Spanish / Portuguese
    r"c[oó]digo(?:\s+de\s+(?:inicio\s+de\s+sesi[oó]n|verificaci[oó]n|acceso|seguridad))?|"
    # Turkish, Indonesian/Malay, Arabic, Persian, Hindi
    r"giri[şs]\s*kodu|do[ğg]rulama\s*kodu|kode|kod|رمز(?:\s+الدخول)?|کد|कोड"
)
_OTP_CONTEXT_RE = re.compile(
    rf"(?:{_CODE_KEYWORDS})[^0-9]{{0,20}}(?<!\d)(\d{{4,6}})(?!\d)",
    re.IGNORECASE,
)
_OTP_PLAIN_RE = re.compile(r"(?<!\d)(\d{5,6})(?!\d)")
# Separators a client may put between the digits of a code. Spaces, no-break
# spaces, hyphens, dots, middle dots and slashes all appear in the wild.
_OTP_SEP = "[\\s\u00a0\u202f\u2007\u2009\u00b7\u2010-\u2015\\-.,/]"
# A maximal digit run with optional inline separators ("4 8 1 9 2 0", "48-19-20").
# Newlines are excluded so unrelated numbers on separate lines never merge.
_OTP_LOOSE_RE = re.compile(rf"(?<!\d)\d(?:{_OTP_SEP}{{0,2}}\d)*(?!\d)")
# Same run, but harvested right after a code keyword so odd separators cannot
# hide it ("Login code: 5\u2061 1 3 4 2 5").
# An IPv4 address such as 5.19.71.3 is six digits once the dots are dropped, so
# it must never be read as a code.
_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
_OTP_ANCHOR_RE = re.compile(rf"(?:{_CODE_KEYWORDS})", re.IGNORECASE)
# "513425 is your Telegram login code": the code can also come before the keyword.
_OTP_BEFORE_RE = re.compile(
    rf"(?<!\d)(\d(?:{_OTP_SEP}{{0,2}}\d){{3,6}})(?!\d)[^0-9]{{0,24}}(?:{_CODE_KEYWORDS})",
    re.IGNORECASE,
)


def normalize_digits(text: object) -> str:
    """Fold unicode digits, zero-width characters and grouped digit runs."""
    cleaned = unicodedata.normalize("NFKC", "" if text is None else str(text))
    cleaned = cleaned.translate(_DIGIT_TRANSLATION)
    cleaned = _ZERO_WIDTH_RE.sub("", cleaned)

    def _compact(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(1))
        return digits if 5 <= len(digits) <= 6 else match.group(1)

    return _GROUPED_DIGITS_RE.sub(_compact, cleaned)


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
    """Return the 5-6 digit login code in a Telegram service message.

    Handles what real clients send today: ``Login code: 123456``, codes on their
    own line, grouped digits (``123 456``), non-ASCII digits and zero-width
    separators. Longer digit runs are never truncated into a wrong code.
    """
    if not isinstance(text, str) or not text:
        return None
    cleaned = normalize_digits(text)
    anchored = _anchored_otp(cleaned)
    if anchored:
        return anchored
    for pattern in (_OTP_CONTEXT_RE, _OTP_PLAIN_RE):
        match = pattern.search(cleaned)
        if match:
            return match.group(1)
    return _loose_otp(cleaned) or _first_line_otp(cleaned)


def strict_otp(text: object) -> str | None:
    """Extract a code only when it follows a code keyword.

    Login code messages always say "Login code: 123456" (or "OTP", "verification
    code"...). Requiring the keyword keeps unrelated numbers - IP addresses, port
    numbers, order ids - from being reported as the code.
    """
    return _anchored_otp(normalize_digits(text))


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _anchored_otp(cleaned: str) -> str | None:
    """Harvest a code that directly follows - or precedes - a code keyword."""
    pattern = re.compile(rf"[^0-9]{{0,12}}({_OTP_SEP}?\d(?:{_OTP_SEP}{{0,2}}\d){{3,6}})(?!\d)")
    for anchor in _OTP_ANCHOR_RE.finditer(cleaned):
        match = pattern.match(cleaned[anchor.end() : anchor.end() + 80])
        if match and not _IPV4_RE.match(match.group(1)):
            digits = _digits(match.group(1))
            if 4 <= len(digits) <= 6:
                return digits
    before = _OTP_BEFORE_RE.search(cleaned)
    if before and not _IPV4_RE.match(before.group(1)):
        digits = _digits(before.group(1))
        if 4 <= len(digits) <= 6:
            return digits
    return None


def _loose_otp(cleaned: str) -> str | None:
    """Find a 5-6 digit code that clients rendered with separators."""
    for match in _OTP_LOOSE_RE.finditer(cleaned):
        if _IPV4_RE.match(match.group(0)):
            continue
        digits = _digits(match.group(0))
        if 5 <= len(digits) <= 6:
            return digits
    return None


def _first_line_otp(cleaned: str) -> str | None:
    """Last resort: a first line that contains nothing but the code."""
    first = cleaned.strip().splitlines()[0] if cleaned.strip() else ""
    if _IPV4_RE.match(first.strip()):
        return None
    digits = _digits(first)
    return digits if 5 <= len(digits) <= 6 else None


def entity_texts(text: object, entities: object) -> list[str]:
    """Return the text covered by each message entity (spoiler, code, bold...).

    Telegram can wrap the login code in a spoiler entity; the entity slice is the
    code itself even when the surrounding markup confuses the parser. Offsets use
    UTF-16 code units, which is what ``encode("utf-16-le")`` gives us.
    """
    if not text or not entities:
        return []
    raw = str(text).encode("utf-16-le")
    slices: list[str] = []
    for entity in entities:
        offset = getattr(entity, "offset", None)
        length = getattr(entity, "length", None)
        if not isinstance(offset, int) or not isinstance(length, int) or length <= 0:
            continue
        chunk = raw[offset * 2 : (offset + length) * 2]
        with suppress(Exception):
            slices.append(chunk.decode("utf-16-le"))
    return slices


def spaced_digits(value: object) -> str:
    """Render a code as ``5 1 3 4 2 5`` so it is easy to read and type."""
    return " ".join(char for char in str(value or "") if char.isdigit())


def _aware(when: datetime, now: datetime | None) -> tuple[datetime, datetime]:
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    return when, reference


def minutes_since(when: object, now: datetime | None = None) -> float | None:
    """Return how many minutes ago ``when`` was, or ``None`` when unknown."""
    if not isinstance(when, datetime):
        return None
    moment, reference = _aware(when, now)
    return max(0.0, (reference - moment).total_seconds() / 60)


def relative_time(when: object, now: datetime | None = None) -> str:
    """Return a short human age such as ``2 min ago``."""
    if not isinstance(when, datetime):
        return "unknown time"
    age = minutes_since(when, now) or 0.0
    if age < 1:
        return "just now"
    if age < 60:
        return f"{int(age)} min ago"
    hours = int(age // 60)
    if hours < 24:
        return f"{hours} h ago"
    days = hours // 24
    if days < 30:
        return f"{days} d ago"
    return _aware(when, now)[0].strftime("%Y-%m-%d")


def mask_digits(text: object, limit: int = 160) -> str:
    """Redact every digit so a message can be shown as a format preview."""
    masked = re.sub(r"\d", "#", "" if text is None else str(text))
    return re.sub(r"\s+", " ", masked).strip()[:limit]


def flood_wait_seconds(exc: BaseException) -> int | None:
    """Return Telegram's flood-wait in seconds for flood errors, else ``None``."""
    seconds = getattr(exc, "seconds", None)
    if isinstance(seconds, int) and "flood" in type(exc).__name__.lower():
        return seconds
    return None


def paginate(items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for index in range(0, len(items), size):
        yield items[index : index + size]
