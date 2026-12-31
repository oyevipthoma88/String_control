"""Force-subscribe gate.

Channels accept a username (``@name``), a public link or an invite link. Only
public channels can be verified with a bot; invite-only channels are shown as a
join button and treated as satisfied because Telegram gives bots no way to
check membership there.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable
from contextlib import suppress

from telethon import errors
from telethon.tl.custom import Button

import env
from Hack import bot
from Hack.database import settings
from Hack.helpers import DIV, S, btn, on_callback, safe_answer
from logger import LOGGER

LOG = LOGGER(__name__)

MEMBERSHIP_TTL = 600.0
_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")
_INVITE_RE = re.compile(r"(?:https?://)?t\.me/(?:joinchat/|\+)([A-Za-z0-9_-]+)")
_PUBLIC_RE = re.compile(r"(?:https?://)?t\.me/([A-Za-z0-9_]{3,64})")

_membership: dict[tuple[int, str], float] = {}


def _normalize(channel: object) -> tuple[str, str, str] | None:
    """Return ``(kind, ident, url)`` for a configured channel, or ``None``."""
    if not isinstance(channel, str):
        return None
    value = channel.strip()
    if not value:
        return None
    lowered = value.lower()

    if match := _INVITE_RE.match(value):
        return ("invite", match.group(1), f"https://t.me/+{match.group(1)}")
    if match := _PUBLIC_RE.match(value):
        name = match.group(1)
        return ("username", name, f"https://t.me/{name}")
    if lowered.startswith(("http://", "https://", "t.me/")):
        return None

    name = value.lstrip("@")
    if not _USERNAME_RE.match(name):
        return None
    return ("username", name, f"https://t.me/{name}")


async def channels() -> list[tuple[str, str, str]]:
    """Configured force-subscribe channels, de-duplicated and normalised."""
    found: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for key, env_value in (("MUST_JOIN", env.MUST_JOIN), ("MUST_JOIN_2", env.MUST_JOIN_2)):
        raw = await settings.get(key, "") or env_value
        normalized = _normalize(raw)
        if normalized is None or normalized[1] in seen:
            continue
        seen.add(normalized[1])
        found.append(normalized)
    return found


async def _is_member(user_id: int, kind: str, ident: str) -> bool:
    if kind != "username":
        return True  # invite-only channels cannot be verified by a bot
    key = (int(user_id), ident)
    now = time.monotonic()
    stamp = _membership.get(key)
    if stamp is not None and now - stamp < MEMBERSHIP_TTL:
        return True
    try:
        await bot.get_permissions(ident, user_id)
    except errors.UserNotParticipantError:
        _membership.pop(key, None)
        return False
    except Exception as exc:
        LOG.debug("membership check failed for %s: %s", ident, exc)
        return True
    _membership[key] = now
    if len(_membership) > 10000:
        cutoff = now - MEMBERSHIP_TTL
        for stale in [key for key, ts in _membership.items() if ts < cutoff]:
            _membership.pop(stale, None)
    return True


async def check(user_id: int | None) -> tuple[bool, str | None]:
    """Return ``(allowed, missing_channel)`` for a user."""
    if user_id is None:
        return True, None
    for kind, ident, _url in await channels():
        if not await _is_member(user_id, kind, ident):
            return False, ident
    return True, None


def join_buttons(configured: Iterable[tuple[str, str, str]]) -> list[list[Button]]:
    rows: list[list[Button]] = []
    for kind, _ident, url in configured:
        label = "📢 Join channel" if kind == "username" else "📢 Join private channel"
        rows.append([Button.url(label, url)])
    rows.append([btn("✅ I joined - verify", "FS_VERIFY", S)])
    return rows


def _join_text(configured: Iterable[tuple[str, str, str]]) -> str:
    lines = [
        "<b>🔒 Join required</b>",
        "",
        "Please join the channel below, then tap <b>Verify</b>.",
        "",
        DIV,
    ]
    for kind, ident, url in configured:
        label = f"@{ident}" if kind == "username" else "invite link"
        lines.append(f"• <a href='{url}'>{label}</a>")
    lines += [DIV, "", "<i>Already joined? Tap Verify again.</i>"]
    return "\n".join(lines)


async def require(event) -> bool:
    """Message-level gate: explain and return ``False`` when not joined."""
    allowed, missing = await check(getattr(event, "sender_id", None))
    if allowed:
        return True
    configured = await channels()
    with suppress(Exception):
        await event.reply(
            _join_text(configured),
            buttons=join_buttons(configured),
            parse_mode="html",
            link_preview=False,
        )
    LOG.info("force-sub block for %s (missing %s)", getattr(event, "sender_id", None), missing)
    return False


@on_callback(b"FS_VERIFY", force_sub=False)
async def verify(event) -> None:
    allowed, missing = await check(event.sender_id)
    if not allowed:
        return await safe_answer(event, f"❌ You have not joined @{missing} yet.", alert=True)
    await safe_answer(event, "✅ Verified")
    with suppress(Exception):
        await event.delete()
    from Hack.plugins.start import show_start

    sender = None
    with suppress(Exception):
        sender = await event.get_sender()
    await show_start(event.sender_id, sender)


__all__ = ["channels", "check", "join_buttons", "require", "verify"]
