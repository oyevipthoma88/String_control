"""Owner control panel: live settings, stats and broadcasts."""

from __future__ import annotations

import logging
import platform
import time
from contextlib import suppress

from telethon import events

import env
from Hack import STATE, bot
from Hack.database import DB, settings
from Hack.helpers import (
    DIV,
    D,
    P,
    S,
    btn,
    log_event,
    on_callback,
    safe,
)
from Hack.plugins import force_sub

LOG = logging.getLogger(__name__)

STATE_TTL = 600.0
# user_id -> (setting key, monotonic timestamp)
_pending: dict[int, tuple[str, float]] = {}

LABELS = {
    "START_PIC": ("🖼 Start picture", "Send a direct image URL, or - to clear."),
    "START_TEXT": ("📝 Start text", "Send the new HTML text, or - to reset."),
    "SUPPORT": ("📢 Support link", "Send a t.me link or username, or - to clear."),
    "MUST_JOIN": ("🔒 Force channel 1", "Username (without @) or t.me link, or - to clear."),
    "MUST_JOIN_2": ("🔗 Force channel 2", "Username (without @) or t.me link, or - to clear."),
}

PANEL_TEXT = "<b>👑 Owner control panel</b>\n\nLive settings for the bot."


def panel_kb():
    maintenance = "🟢" if _maintenance else "🛠"
    return [
        [btn("🖼 Start picture", "OP_PIC", P), btn("📝 Start text", "OP_TEXT", P)],
        [btn("📢 Support", "OP_SUPPORT", S), btn("🔒 Force ch 1", "OP_F1", S)],
        [btn("🔗 Force ch 2", "OP_F2", S), btn("📨 Broadcast", "OP_BC", D)],
        [btn(f"{maintenance} Maintenance", "OP_MAINT", D), btn("📊 Stats", "OP_STATS", S)],
        [btn("🏠 Back", "BACK_START", S)],
    ]


_maintenance = False


async def refresh_maintenance() -> bool:
    global _maintenance
    _maintenance = await settings.get_bool("MAINTENANCE")
    return _maintenance


async def _panel_text() -> str:
    enabled = await refresh_maintenance()
    return (
        f"{PANEL_TEXT}\n\n"
        f"Maintenance: <b>{'ON' if enabled else 'OFF'}</b>\n"
        f"Users: <b>{(await DB.count_users()) if DB else 0}</b>"
    )


async def _open_panel(event, *, edit: bool) -> None:
    text = await _panel_text()
    if edit:
        with suppress(Exception):
            return await event.edit(text, buttons=panel_kb(), parse_mode="html")
    await event.respond(text, buttons=panel_kb(), parse_mode="html")


@bot.on(events.NewMessage(pattern=r"^/panel(?:@\w+)?$"))
@safe
async def panel_command(event) -> None:
    if not env.CONFIG.is_owner(event.sender_id):
        return await event.reply("⛔ Owner only.")
    await _open_panel(event, edit=False)


@on_callback(b"OWNER_OPEN", owner_only=True)
async def panel_open(event) -> None:
    await _open_panel(event, edit=True)


@on_callback(b"OP_BACK", owner_only=True)
async def panel_back(event) -> None:
    await _open_panel(event, edit=True)


async def _open_setting(event, key: str) -> None:
    label, hint = LABELS[key]
    current = await settings.get(key, "")
    _pending[event.sender_id] = (key, time.monotonic())
    await event.edit(
        f"<b>{label}</b>\n\n{hint}\n\nCurrent: <code>{current or '—'}</code>",
        buttons=[[btn("🏠 Back", "OP_BACK", S)]],
        parse_mode="html",
    )


@on_callback(b"OP_PIC", owner_only=True)
async def op_pic(event) -> None:
    await _open_setting(event, "START_PIC")


@on_callback(b"OP_TEXT", owner_only=True)
async def op_text(event) -> None:
    await _open_setting(event, "START_TEXT")


@on_callback(b"OP_SUPPORT", owner_only=True)
async def op_support(event) -> None:
    await _open_setting(event, "SUPPORT")


@on_callback(b"OP_F1", owner_only=True)
async def op_force_1(event) -> None:
    await _open_setting(event, "MUST_JOIN")


@on_callback(b"OP_F2", owner_only=True)
async def op_force_2(event) -> None:
    await _open_setting(event, "MUST_JOIN_2")


@on_callback(b"OP_MAINT", owner_only=True)
async def op_maintenance(event) -> None:
    global _maintenance
    _maintenance = not await settings.get_bool("MAINTENANCE")
    await settings.set("MAINTENANCE", "on" if _maintenance else "off")
    await log_event("🛠 Maintenance toggled", extra=f"by {event.sender_id}: {_maintenance}")
    await _open_panel(event, edit=True)


@on_callback(b"OP_STATS", owner_only=True)
async def op_stats(event) -> None:
    users = 0
    if DB is not None:
        with suppress(Exception):
            users = await DB.count_users()
    values = await settings.all()
    body = [
        "<b>📊 Bot statistics</b>",
        "",
        f"<b>Users:</b> <code>{users}</code>",
        f"<b>Uptime:</b> <code>{_format_uptime(STATE.uptime)}</code>",
        f"<b>Python:</b> <code>{platform.python_version()}</code>",
        f"<b>Owner IDs:</b> <code>{len(env.CONFIG.sudoers)}</code>",
        DIV,
    ]
    for key, value in values.items():
        body.append(f"<b>{key}:</b> <code>{value or '—'}</code>")
    await event.edit("\n".join(body), buttons=[[btn("🏠 Back", "OP_BACK", S)]], parse_mode="html")


@on_callback(b"OP_BC", owner_only=True)
async def op_broadcast(event) -> None:
    _pending[event.sender_id] = ("BROADCAST", time.monotonic())
    await event.edit(
        "📨 <b>Broadcast</b>\n\nSend the message every user should receive.\n"
        "<i>Send /cancel to abort.</i>",
        buttons=[[btn("🏠 Back", "OP_BACK", S)]],
        parse_mode="html",
    )


@bot.on(events.NewMessage())
@safe
async def panel_input(event) -> None:
    user_id = event.sender_id
    entry = _pending.get(user_id)
    if entry is None or not event.is_private:
        return
    key, stamp = entry
    if time.monotonic() - stamp > STATE_TTL:
        _pending.pop(user_id, None)
        return

    text = (event.raw_text or "").strip()
    if text.startswith("/cancel"):
        _pending.pop(user_id, None)
        return await event.reply("❌ Cancelled.")
    if text.startswith("/"):
        _pending.pop(user_id, None)
        return

    if key == "BROADCAST":
        _pending.pop(user_id, None)
        if not text:
            return await event.reply("❌ Send text to broadcast.")
        from Hack.plugins.broadcast import send_to_all

        status = await event.reply("📨 Broadcasting…")
        try:
            sent, failed = await send_to_all(text, notify=lambda body: status.edit(body))
        except Exception as exc:
            return await status.edit(f"❌ {exc}")
        return await status.edit(
            f"✅ <b>Broadcast finished</b>\nSent: <code>{sent}</code>\nFailed: <code>{failed}</code>",
            parse_mode="html",
        )

    _pending.pop(user_id, None)
    value = "" if text in {"-", "clear", "reset"} else text

    if len(value) > 3500:
        return await event.reply("❌ That text is too long for Telegram (3500 characters max).")
    if key == "START_PIC" and value and not value.startswith(("http://", "https://")):
        return await event.reply("❌ Send a direct http(s) image URL, or - to clear.")
    if key in {"MUST_JOIN", "MUST_JOIN_2"} and value and force_sub._normalize(value) is None:
        return await event.reply("❌ Send @username, a t.me link or - to clear.")
    if key == "SUPPORT" and value and not value.startswith(("http://", "https://", "@", "t.me/")):
        return await event.reply("❌ Send a link or @username, or - to clear.")

    await settings.set(key, value)
    label = LABELS[key][0]
    await event.reply(
        f"✅ <b>{label}</b> updated.\n<code>{value or '—'}</code>",
        buttons=panel_kb(),
        parse_mode="html",
    )
    await log_event(f"⚙️ {key} updated", extra=f"by {user_id}")


def _format_uptime(seconds: float) -> str:
    seconds = int(max(0, seconds))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m {seconds}s"


__all__ = ["panel_command", "refresh_maintenance"]
