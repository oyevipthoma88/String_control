"""Owner-only announcements to every user that ever started the bot."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

from telethon import events
from telethon.errors import FloodWaitError

import env
from Hack import bot
from Hack.database import DB
from Hack.helpers import safe

LOG = logging.getLogger(__name__)


async def send_to_all(text: str, notify=None) -> tuple[int, int]:
    """Send ``text`` to every stored user. Returns ``(sent, failed)``."""
    if DB is None:
        raise RuntimeError("MONGO_URL is not configured, so there is nobody to message")

    sent = failed = 0
    async for user_id in DB.get_users():
        try:
            await bot.send_message(user_id, text, parse_mode="html", link_preview=False)
            sent += 1
        except FloodWaitError as exc:
            await asyncio.sleep(exc.seconds + 1)
            with suppress(Exception):
                await bot.send_message(user_id, text, parse_mode="html", link_preview=False)
                sent += 1
                continue
            failed += 1
        except Exception:
            # Retry once without HTML in case the owner's markup is invalid.
            try:
                await bot.send_message(user_id, text, link_preview=False)
                sent += 1
            except Exception:
                failed += 1
        if notify is not None and (sent + failed) % 20 == 0:
            await notify(f"📨 {sent} sent · {failed} failed")
        await asyncio.sleep(0.05)
    return sent, failed


@bot.on(events.NewMessage(pattern=r"^/broadcast(?:@\w+)?(?:\s+([\s\S]+))?$"))
@safe
async def broadcast_command(event) -> None:
    if not env.CONFIG.is_owner(event.sender_id):
        return
    if not event.is_private:
        return await event.reply("Please run broadcasts in a private chat.")

    text = (event.pattern_match.group(1) or "").strip()
    reply = await event.get_reply_message()
    if reply is not None and not text:
        text = reply.message or ""
    if not text:
        return await event.reply(
            "Usage: <code>/broadcast your message</code>\n"
            "or reply to a message with <code>/broadcast</code>.",
            parse_mode="html",
        )

    status = await event.reply("📨 Broadcasting…")
    sent, failed = await send_to_all(text, notify=lambda body: status.edit(body))
    await status.edit(
        f"✅ <b>Broadcast finished</b>\nSent: <code>{sent}</code>\nFailed: <code>{failed}</code>",
        parse_mode="html",
    )
    LOG.info("broadcast by %s: sent=%s failed=%s", event.sender_id, sent, failed)


__all__ = ["send_to_all"]
