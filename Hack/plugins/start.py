"""Entry point: /start, /help, /session, /convert and the start screen."""

from __future__ import annotations

import logging
from contextlib import suppress

from telethon import events

import env
from Hack import bot
from Hack.database import DB, settings
from Hack.helpers import (
    DIV,
    START_TEXT,
    feature_summary,
    log_event,
    safe,
    send_media_safe,
    start_buttons,
)
from Hack.plugins import force_sub

LOG = logging.getLogger(__name__)


def _pattern(command: str) -> str:
    return rf"^/{command}(?:@\w+)?(?:\s|$)"


async def show_start(uid: int, sender=None) -> None:
    """Render the start screen, honouring owner configured text and picture."""
    text = await settings.get("START_TEXT", "") or START_TEXT
    if len(text) < 20:
        text = START_TEXT
    picture = await settings.get("START_PIC", "") or env.START_PIC
    try:
        await send_media_safe(uid, picture, text, start_buttons(env.CONFIG.is_owner(uid)))
    except Exception as exc:
        # Owner configured text may contain invalid HTML - fall back to plain text.
        LOG.warning("start screen fallback for %s: %s", uid, exc)
        await bot.send_message(uid, text, buttons=start_buttons(env.CONFIG.is_owner(uid)))
    if sender is not None:
        await log_event("🚀 Bot started", sender)


@bot.on(events.NewMessage(pattern=_pattern("start")))
@safe
async def start(event) -> None:
    uid = event.sender_id
    if DB is not None:
        with suppress(Exception):
            await DB.add_user(uid)
    if await settings.get_bool("MAINTENANCE") and not env.CONFIG.is_owner(uid):
        return await event.reply(
            "🛠 <b>Maintenance mode</b>\n\nPlease try again later.", parse_mode="html"
        )
    if not await force_sub.require(event):
        return
    sender = None
    with suppress(Exception):
        sender = await event.get_sender()
    await show_start(uid, sender)


@bot.on(events.NewMessage(pattern=_pattern("help")))
@safe
async def help_cmd(event) -> None:
    if not await force_sub.require(event):
        return
    text = (
        "<b>📖 Apex help</b>\n\n"
        f"{DIV}\n"
        f"{feature_summary()}\n"
        f"{DIV}\n\n"
        "<b>Commands</b>\n"
        "• /start — start screen\n"
        "• /hack — open the session vault\n"
        "• /session — show or clear the cached session\n"
        "• /convert — convert Pyrogram ⇄ Telethon\n"
        "• /panel — owner panel (owners only)\n\n"
        "<i>Sessions stay in memory and expire automatically.</i>"
    )
    await event.reply(text, parse_mode="html", link_preview=False)


@bot.on(events.NewMessage(pattern=_pattern("hack")))
@safe
async def open_vault(event) -> None:
    if not event.is_private:
        return await event.reply("Please use this bot in a private chat.")
    if not await force_sub.require(event):
        return
    from Hack.helpers import KEYBOARD1, MENU1

    await event.reply(MENU1, buttons=KEYBOARD1, parse_mode="html", link_preview=False)


@bot.on(events.NewMessage(pattern=_pattern("session")))
@safe
async def session_cmd(event) -> None:
    from Hack.core import sessions
    from Hack.core.session_utils import mask
    from Hack.helpers import P, btn

    text = (event.raw_text or "").strip().lower()
    if text.endswith("clear"):
        sessions.clear(event.sender_id)
        return await event.reply("✅ Cached session cleared. Send a new string next time.")
    cached = sessions.get(event.sender_id)
    if cached:
        ttl_minutes = max(1, env.SESSION_TTL // 60)
        return await event.reply(
            f"✅ Cached session active <code>{mask(cached)}</code>\n"
            f"Expires after {ttl_minutes} min of inactivity.",
            parse_mode="html",
            buttons=[[btn("🧹 Clear", "SESSION_CLEAR", P)]],
        )
    await event.reply("ℹ️ No cached session. Use /hack to start a tool.")


@bot.on(events.NewMessage(pattern=_pattern("convert")))
@safe
async def convert_cmd(event) -> None:
    if not await force_sub.require(event):
        return
    from Hack.core.session_utils import SessionFormatError
    from Hack.functions import ask_session, convert_session, describe_session

    async with bot.conversation(event.chat_id) as conv:
        raw = await ask_session(conv)
        if not raw:
            return
        try:
            target, converted = convert_session(raw)
            details = describe_session(raw)
        except SessionFormatError as exc:
            return await conv.send_message(
                f"❌ <b>Conversion failed</b>\n<code>{exc}</code>", parse_mode="html"
            )
        await conv.send_message(
            f"🔄 <b>Converted to {target}</b>\n"
            f"<pre>{converted}</pre>\n\n"
            f"<i>{details}</i>\n\n"
            "⚠️ Delete this message after copying it.",
            parse_mode="html",
            link_preview=False,
        )
        sender = None
        with suppress(Exception):
            sender = await event.get_sender()
        await log_event("🔄 Session converted", sender)


@bot.on(events.CallbackQuery(data=b"SESSION_CLEAR"))
async def session_clear(event) -> None:
    from Hack.core import sessions

    sessions.clear(event.sender_id)
    with suppress(Exception):
        await event.answer("Cleared")
    with suppress(Exception):
        await event.edit("🧹 Cached session cleared.", buttons=None)


@bot.on(events.NewMessage(pattern=_pattern("ping")))
@safe
async def ping(event) -> None:
    await event.reply("🏓 pong")


__all__ = ["show_start", "start"]
