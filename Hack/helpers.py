"""UI building blocks, the callback decorator and safe senders."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from functools import wraps
from io import BytesIO
from typing import Any

from telethon import Button
from telethon.errors import (
    AlreadyInConversationError,
    FloodWaitError,
    RPCError,
    UserIsBlockedError,
)
from telethon.events import CallbackQuery

import env
from Hack import bot
from Hack.core.errors import report_error, sanitize
from Hack.core.utils import DIVIDER as DIV
from Hack.core.utils import esc, is_http_url

LOG = logging.getLogger(__name__)

PRIMARY = "primary"
DANGER = "danger"
SUCCESS = "success"
#: Backwards compatible aliases used by the plugins.
P, D, S = PRIMARY, DANGER, SUCCESS

LETTERS = "ABCDEFGHIJKLMNOP"
FEATURES = {
    "A": "Channels",
    "B": "Account info",
    "C": "Ban all",
    "D": "OTP finder",
    "E": "Join",
    "F": "Leave",
    "G": "Delete chat",
    "H": "2FA check",
    "I": "Terminate sessions",
    "J": "Delete account",
    "K": "Leave all",
    "L": "Broadcast",
    "M": "Logout",
    "N": "Scrap members",
    "O": "Demote",
    "P": "Promote",
}

#: letter -> handler, filled by :func:`on_callback` (used by tests and /help).
HANDLERS: dict[str, Callable[..., Awaitable[None]]] = {}


def btn(text: str, data: Any, style: str | None = None) -> Button:
    """Build an inline button, tolerating Telethon builds without ``style``."""
    try:
        return Button.inline(text, data=data, style=style) if style else Button.inline(text, data=data)
    except TypeError:
        return Button.inline(text, data=data)


START_TEXT = (
    "<b>🛡️ APEX STRING CONTROL</b>\n"
    "<i>Secure · Fast · Reliable</i>\n\n"
    "<b>Your Telegram session cockpit.</b>\n"
    "Inspect, convert and manage Pyrogram &amp; Telethon sessions "
    "with bank-grade hygiene.\n\n"
    f"{DIV}\n"
    "<b>⚡ What you can do</b>\n"
    "• <b>Inspect</b> account, 2FA status, active datacenter\n"
    "• <b>Convert</b> Pyrogram ⇄ Telethon session strings\n"
    "• <b>Revoke</b> every other session in one tap\n"
    "• <b>Manage</b> groups, channels &amp; admin rights\n"
    "• <b>Broadcast</b> to all of your chats\n"
    f"{DIV}\n\n"
    "<b>🔒 Sessions are cached in memory only</b>\n\n"
    "<i>Tap a module below to begin.</i>"
)

MENU1 = (
    "<b>🔐 SESSION VAULT — Part 1</b>\n"
    "<i>Account &amp; chat tools</i>\n\n"
    f"{DIV}\n"
    "<b>A</b> 📢 Channels — list the public channels you own\n"
    "<b>B</b> 👤 Account — id, name, phone, datacenter\n"
    "<b>C</b> 🚫 Ban all — remove every member of a group\n"
    "<b>D</b> 🔍 OTP finder — read recent Telegram login codes\n"
    "<b>E</b> ➕ Join — join a group or channel\n"
    "<b>F</b> ➖ Leave — leave a group or channel\n"
    "<b>G</b> 🗑 Delete — delete a group or channel you own\n"
    "<b>H</b> 🔐 2FA — check whether two-step is enabled\n"
    f"{DIV}\n"
    "<i>Tap A–H below · Next for part 2</i>"
)

MENU2 = (
    "<b>🔐 SESSION VAULT — Part 2</b>\n"
    "<i>Sessions &amp; admin tools</i>\n\n"
    f"{DIV}\n"
    "<b>I</b> 🛑 Terminate — kill every other session\n"
    "<b>J</b> ⚠️ Delete account — permanent, cannot be undone\n"
    "<b>K</b> 🚪 Leave all — leave every group and channel\n"
    "<b>L</b> 📨 Broadcast — message your chats\n"
    "<b>M</b> 🔓 Logout — end this session\n"
    "<b>N</b> 🧲 Scrap — copy members to another chat\n"
    "<b>O</b> ⬇️ Demote — remove admin rights\n"
    "<b>P</b> ⬆️ Promote — grant admin rights\n"
    f"{DIV}\n"
    "<i>Tap I–P below · Back for part 1</i>"
)

KEYBOARD1 = [
    [btn("A", "A", P), btn("B", "B", P), btn("C", "C", D), btn("D", "D", P)],
    [btn("E", "E", P), btn("F", "F", P), btn("G", "G", D), btn("H", "H", S)],
    [btn("▶ Next", "NEXT_PAGE", S)],
]

KEYBOARD2 = [
    [btn("I", "I", D), btn("J", "J", D), btn("K", "K", D), btn("L", "L", P)],
    [btn("M", "M", D), btn("N", "N", P), btn("O", "O", S), btn("P", "P", S)],
    [btn("◀ Back", "PREV_PAGE", S)],
]


def start_buttons(is_owner: bool = False) -> list[list[Button]]:
    rows = [
        [btn("🔐 Session Vault", "VAULT", P), btn("👤 My Account", "ACCOUNT", P)],
        [btn("🔄 Convert", "CONVERT", P), btn("📖 Help", "HELP", S)],
        [btn("📡 Bot Status", "STATUS", S)],
    ]
    if is_owner:
        rows.append([btn("👑 Owner Panel", "OWNER_OPEN", D)])
    return rows


# ---------------------------------------------------------------------------
# Callback plumbing
# ---------------------------------------------------------------------------
def _gate(user_id: int | None, letter: str | None) -> str | None:
    """Return an alert message when the user may not run the handler."""
    if letter and letter in env.DISABLED:
        return f"🚫 {FEATURES.get(letter, letter)} is disabled by the owner."
    return None


async def _force_sub_ok(user_id: int) -> tuple[bool, str | None]:
    from Hack.plugins import force_sub  # local import: force_sub imports this module

    return await force_sub.check(user_id)


def on_callback(
    data: Any,
    *,
    letter: str | None = None,
    owner_only: bool = False,
    force_sub: bool = True,
) -> Callable:
    """Register a callback handler with the shared guard rails.

    Every handler answers the callback exactly once, honours
    ``DISABLED``/maintenance mode, enforces the force-subscribe gate (unless
    disabled for this handler) and reports errors instead of dying silently.
    """

    def decorator(func: Callable[[Any], Awaitable[None]]) -> Callable:
        key = letter or (data if isinstance(data, str) and len(data) == 1 else None)
        if key:
            HANDLERS[key.upper()] = func

        @wraps(func)
        async def wrapper(event) -> None:
            user_id = getattr(event, "sender_id", None)
            is_owner = env.CONFIG.is_owner(user_id)

            problem = _gate(user_id, key)
            if problem:
                return await safe_answer(event, problem, alert=True)

            if owner_only and not is_owner:
                return await safe_answer(event, "⛔ Owner only", alert=True)

            from Hack.database import settings  # local: avoids import cycles

            if await settings.get_bool("MAINTENANCE") and not is_owner:
                return await safe_answer(event, "🛠 Maintenance mode, try later", alert=True)

            if force_sub and not is_owner:
                ok, missing = await _force_sub_ok(user_id)
                if not ok:
                    return await safe_answer(
                        event, f"🔒 Join {missing or 'the channel'} first", alert=True
                    )

            # Acknowledge only after every gate passed, so alerts are not swallowed.
            await safe_answer(event)

            try:
                await func(event)
            except asyncio.CancelledError:
                raise
            except UserIsBlockedError:
                LOG.info("user %s blocked the bot", user_id)
            except AlreadyInConversationError:
                await safe_answer(event, "⚠️ Another flow is open. Finish it or /cancel", alert=True)
            except Exception as exc:
                await report_error(exc, f"callback {key or data!r}", user_id)
                with suppress(Exception):
                    await event.reply(
                        f"❌ <b>Something went wrong</b>\n<code>{sanitize(exc, 300)}</code>",
                        parse_mode="html",
                    )

        bot.add_event_handler(wrapper, CallbackQuery(data=data))
        return wrapper

    return decorator


def safe(func: Callable[..., Awaitable[None]]) -> Callable[..., Awaitable[None]]:
    """Wrap a message handler so exceptions never kill the update loop."""

    @wraps(func)
    async def wrapper(event, *args, **kwargs):
        try:
            return await func(event, *args, **kwargs)
        except asyncio.CancelledError:
            raise
        except FloodWaitError as exc:
            LOG.warning("flood wait %ss in %s", exc.seconds, func.__name__)
            with suppress(Exception):
                await event.reply(f"⏳ Telegram asked to wait {exc.seconds}s. Try again later.")
        except RPCError as exc:
            LOG.warning("rpc error in %s: %s", func.__name__, exc)
            with suppress(Exception):
                await event.reply(f"❌ Telegram error: {sanitize(exc, 300)}")
        except Exception as exc:
            await report_error(exc, f"handler {func.__name__}", getattr(event, "sender_id", None))
            with suppress(Exception):
                await event.reply(f"⚠️ {sanitize(exc, 300)}")

    return wrapper


async def safe_answer(event, text: str | None = None, alert: bool = False) -> None:
    """Answer a callback query, ignoring errors from already-answered queries."""
    with suppress(Exception):
        await event.answer(text, alert=alert)


async def edit_or_reply(event, text: str, buttons=None, parse_mode: str = "html") -> None:
    """Edit the callback message, falling back to a fresh reply."""
    try:
        await event.edit(text, buttons=buttons, parse_mode=parse_mode, link_preview=False)
    except Exception:
        with suppress(Exception):
            await event.respond(text, buttons=buttons, parse_mode=parse_mode, link_preview=False)


# ---------------------------------------------------------------------------
# Media / logging helpers
# ---------------------------------------------------------------------------
_IMAGE_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF8", b"RIFF")


def _looks_like_image(data: bytes) -> bool:
    return any(data.startswith(magic) for magic in _IMAGE_MAGIC)


async def _download_image(url: str) -> bytes | None:
    """Stream an image with a hard size cap so a bad URL cannot exhaust memory."""
    import httpx

    limit = env.CONFIG.max_media_bytes
    try:
        async with httpx.AsyncClient(
            timeout=env.CONFIG.http_timeout, follow_redirects=True
        ) as http:
            async with http.stream("GET", url) as response:
                if response.status_code != 200:
                    LOG.warning("start pic rejected (status=%s)", response.status_code)
                    return None
                declared = int(response.headers.get("content-length") or 0)
                if declared > limit:
                    LOG.warning("start pic too large (%s bytes)", declared)
                    return None
                buffer = bytearray()
                async for chunk in response.aiter_bytes():
                    buffer.extend(chunk)
                    if len(buffer) > limit:
                        LOG.warning("start pic exceeded %s bytes, aborted", limit)
                        return None
    except Exception as exc:
        LOG.warning("start pic download failed: %s", exc)
        return None
    data = bytes(buffer)
    if not _looks_like_image(data):
        LOG.warning("start pic is not a recognised image: %s", url)
        return None
    return data


async def send_media_safe(chat_id: int, pic: str, caption: str, buttons=None, parse_mode="html") -> bool:
    """Send the start screen, degrading gracefully to plain text."""
    caption = caption or ""
    if pic and is_http_url(pic):
        data = await _download_image(pic)
        if data is not None:
            stream = BytesIO(data)
            stream.name = "start.jpg"
            try:
                await bot.send_file(
                    chat_id,
                    stream,
                    caption=caption,
                    buttons=buttons,
                    parse_mode=parse_mode,
                    force_document=False,
                )
                return True
            except Exception as exc:
                LOG.warning("start pic upload failed: %s", exc)
    await bot.send_message(chat_id, caption, buttons=buttons, parse_mode=parse_mode, link_preview=False)
    return False


async def log_event(title: str, user: Any = None, extra: str = "") -> None:
    """Mirror an action into the log group, redacting anything secret."""
    if not env.LOG_GROUP_ID:
        return
    name = getattr(user, "first_name", None) or "—"
    username = getattr(user, "username", None)
    user_id = getattr(user, "id", None)
    body = [f"<b>{esc(sanitize(title, 200))}</b>"]
    if user_id is not None:
        body.append(f"👤 {esc(sanitize(name, 64))} · <code>{user_id}</code>")
    if username:
        body.append(f"🔗 @{esc(sanitize(username, 64))}")
    if extra:
        body.append(esc(sanitize(extra, 1500)))
    try:
        await bot.send_message(
            env.LOG_GROUP_ID, "\n".join(body), parse_mode="html", link_preview=False
        )
    except Exception as exc:
        LOG.debug("log_event failed: %s", exc)


async def confirm(conv, prompt: str, keyword: str = "YES", timeout: int = 120) -> bool:
    """Ask the user to type ``keyword`` before a destructive action runs."""
    await conv.send_message(
        f"{prompt}\n\n<b>Type</b> <code>{keyword}</code> <b>to continue, "
        "or anything else to cancel.</b>",
        parse_mode="html",
    )
    try:
        reply = await conv.get_response(timeout=timeout)
    except asyncio.TimeoutError:
        await conv.send_message("⌛ Timed out. Nothing was changed.")
        return False
    with suppress(Exception):
        await reply.delete()
    answer = (reply.text or "").strip()
    if answer.startswith("/"):
        await conv.send_message("❌ Cancelled. Nothing was changed.")
        return False
    if answer.upper() != keyword.upper():
        await conv.send_message("❌ Cancelled. Nothing was changed.")
        return False
    return True


async def ask_text(conv, prompt: str, timeout: int = 180) -> str | None:
    """Ask for a free-text answer, deleting the question and the answer."""
    question = await conv.send_message(prompt, parse_mode="html")
    try:
        reply = await conv.get_response(timeout=timeout)
    except asyncio.TimeoutError:
        with suppress(Exception):
            await question.delete()
        await conv.send_message("⌛ Timed out. Please start again.")
        return None
    for message in (question, reply):
        with suppress(Exception):
            await message.delete()
    text = (reply.text or "").strip()
    if not text or text.startswith("/"):
        if text.startswith("/"):
            await conv.send_message("❌ Cancelled.")
        else:
            await conv.send_message("❌ I need text, please start again.")
        return None
    return text


async def progress_reporter(conv, text: str):
    """Return a callable that edits a status message with progress updates."""
    message = await conv.send_message(text, parse_mode="html")

    async def report(update: str) -> None:
        with suppress(Exception):
            await message.edit(update, parse_mode="html")

    return report


def feature_summary() -> str:
    rows = [f"<b>{letter}</b> {FEATURES[letter]}" for letter in LETTERS]
    disabled = sorted(env.DISABLED)
    body = " · ".join(rows[:8]) + "\n" + " · ".join(rows[8:])
    if disabled:
        body += f"\n\n🚫 disabled: <code>{' '.join(disabled)}</code>"
    return body
