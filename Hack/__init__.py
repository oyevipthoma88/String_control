"""Bot client and small runtime state container.

Importing this module only *builds* the client, it never touches the network,
so plugins can register handlers at import time and tests can import the
package without real credentials.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from telethon import TelegramClient
from telethon.sessions import StringSession

import env
from logger import LOGGER

LOG = LOGGER(__name__)

# Telethon rejects an empty api_id, so use a placeholder when the real values
# are absent. ``start_bot()`` validates the configuration before connecting, so
# the placeholder is never used against Telegram.
bot = TelegramClient(
    StringSession(env.BOT_SESSION or None),
    env.API_ID or 1,
    env.API_HASH or "0" * 32,
    connection_retries=5,
    request_retries=5,
    retry_delay=1,
    auto_reconnect=True,
    timeout=20,
    device_model="Apex String Control",
    system_version="2.0",
    app_version="2.0",
)


@dataclass
class BotState:
    """Identity and lifecycle information resolved after login."""

    user_id: int = 0
    name: str = ""
    username: str = ""
    started_at: float = 0.0

    @property
    def uptime(self) -> float:
        return time.time() - self.started_at if self.started_at else 0.0

    @property
    def handle(self) -> str:
        return f"@{self.username}" if self.username else self.name or "bot"

    def update(self, me: Any) -> None:
        self.user_id = int(getattr(me, "id", 0) or 0)
        first = getattr(me, "first_name", None) or ""
        last = getattr(me, "last_name", None) or ""
        self.name = " ".join(part for part in (first, last) if part) or "Apex"
        self.username = (getattr(me, "username", None) or "").lower()
        self.started_at = time.time()


STATE = BotState()


async def start_bot() -> BotState:
    """Log the bot in and announce startup in the log group."""
    env.CONFIG.require()
    await bot.start(bot_token=env.BOT_TOKEN)
    me = await bot.get_me()
    if me is None:
        raise RuntimeError("Telegram did not return bot identity")
    STATE.update(me)
    LOG.info("Bot started as %s (id=%s)", STATE.handle, STATE.user_id)
    if env.LOG_GROUP_ID:
        try:
            await bot.send_message(
                env.LOG_GROUP_ID,
                f"<b>🚀 {STATE.name} is online</b>",
                parse_mode="html",
                link_preview=False,
            )
        except Exception as exc:
            LOG.warning("Cannot post to LOG_GROUP_ID: %s", exc)
    return STATE


async def shutdown() -> None:
    """Disconnect cleanly so Heroku restarts do not leave sessions behind."""
    try:
        if bot.is_connected():
            await bot.disconnect()
    except Exception as exc:  # pragma: no cover - best effort
        LOG.debug("disconnect failed: %s", exc)
    try:
        from Hack.database import DB

        if DB is not None:
            DB.close()
    except Exception as exc:  # pragma: no cover - best effort
        LOG.debug("mongo close failed: %s", exc)
