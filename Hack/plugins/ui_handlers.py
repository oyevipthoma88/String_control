"""Dashboard buttons reachable from the start screen."""

from __future__ import annotations

import logging
import platform
from contextlib import suppress

from telethon import __version__ as telethon_version

import env
from Hack import STATE
from Hack.core import sessions
from Hack.core.utils import human_duration
from Hack.database import DB
from Hack.helpers import (
    DIV,
    KEYBOARD1,
    KEYBOARD2,
    MENU1,
    MENU2,
    START_TEXT,
    S,
    btn,
    edit_or_reply,
    feature_summary,
    on_callback,
    start_buttons,
)

LOG = logging.getLogger(__name__)


@on_callback(b"BACK_START")
async def back_start(event) -> None:
    await edit_or_reply(
        event, START_TEXT, buttons=start_buttons(env.CONFIG.is_owner(event.sender_id))
    )


@on_callback(b"VAULT")
async def vault(event) -> None:
    await edit_or_reply(event, MENU1, buttons=KEYBOARD1)


@on_callback(b"NEXT_PAGE")
async def next_page(event) -> None:
    await edit_or_reply(event, MENU2, buttons=KEYBOARD2)


@on_callback(b"PREV_PAGE")
async def prev_page(event) -> None:
    await edit_or_reply(event, MENU1, buttons=KEYBOARD1)


@on_callback(b"ACCOUNT")
async def account_hint(event) -> None:
    await edit_or_reply(
        event,
        "<b>👤 Account</b>\n\nOpen the vault and tap <b>B</b> to inspect the "
        "account behind a session string.",
        buttons=[[btn("🏠 Back", "BACK_START", S)]],
    )


@on_callback(b"CONVERT")
async def convert_hint(event) -> None:
    await edit_or_reply(
        event,
        "<b>🔄 Convert session</b>\n\nSend <code>/convert</code> and paste a "
        "Pyrogram or Telethon string - the bot returns the other format.",
        buttons=[[btn("🏠 Back", "BACK_START", S)]],
    )


@on_callback(b"HELP")
async def help_screen(event) -> None:
    text = (
        "<b>📖 Apex help</b>\n\n"
        "<b>1.</b> Tap <b>Session Vault</b> and pick a letter.\n"
        "<b>2.</b> Send a valid session string when asked (once per hour).\n"
        "<b>3.</b> Follow the prompts - destructive actions ask for confirmation.\n\n"
        f"{DIV}\n{feature_summary()}"
    )
    await edit_or_reply(event, text, buttons=[[btn("🏠 Back", "BACK_START", S)]])


@on_callback(b"STATUS")
async def status_screen(event) -> None:
    users = 0
    if DB is not None:
        with suppress(Exception):
            users = await DB.count_users()
    text = (
        "<b>📡 Bot status</b>\n\n"
        f"<b>Bot:</b> {STATE.handle}\n"
        f"<b>Uptime:</b> <code>{human_duration(STATE.uptime)}</code>\n"
        f"<b>Users:</b> <code>{users}</code>\n"
        f"<b>Cached sessions:</b> <code>{sessions.size()}</code>\n"
        f"<b>Telethon:</b> <code>{telethon_version}</code>\n"
        f"<b>Python:</b> <code>{platform.python_version()}</code>\n"
        f"<b>Mongo:</b> <code>{'connected' if DB else 'not configured'}</code>"
    )
    await edit_or_reply(event, text, buttons=[[btn("🏠 Back", "BACK_START", S)]])


__all__ = ["back_start"]
