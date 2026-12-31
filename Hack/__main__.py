"""Bot entry point: ``python -m Hack``."""

from __future__ import annotations

import asyncio
import signal

import env
from logger import LOGGER, setup_logging

LOG = LOGGER(__name__)


async def _prepare_database() -> None:
    from Hack.database import DB

    if DB is None:
        return
    try:
        if await DB.ping():
            await DB.init_indexes()
            LOG.info("MongoDB ready")
    except Exception as exc:  # pragma: no cover - depends on the deployment
        LOG.error("MongoDB unavailable: %s", exc)


def _describe_start_failure(exc: BaseException) -> str:
    """Turn Telegram's startup errors into one actionable sentence."""
    name = type(exc).__name__
    if name == "ApiIdInvalidError":
        return "Telegram rejected API_ID/API_HASH. Re-copy them from my.telegram.org."
    if name in {"AccessTokenInvalidError", "AccessTokenExpiredError"}:
        return "Telegram rejected BOT_TOKEN. Generate a new one with @BotFather."
    if name in {"AuthKeyUnregisteredError", "AuthKeyDuplicatedError"}:
        return "BOT_SESSION is no longer valid. Unset it or use a fresh session string."
    if isinstance(exc, (OSError, asyncio.TimeoutError)):
        return f"Cannot reach Telegram: {exc}. Check the network and try again."
    return f"{name}: {exc}"


async def main() -> None:
    setup_logging(env.LOG_LEVEL)
    try:
        env.CONFIG.require()
    except env.ConfigError as exc:
        LOG.error("Configuration error: %s", exc)
        raise SystemExit(1) from exc

    from Hack import bot, shutdown, start_bot
    from Hack.plugins import load_plugins

    load_plugins()
    await _prepare_database()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda: asyncio.ensure_future(bot.disconnect()))
        except NotImplementedError:  # pragma: no cover - Windows
            pass

    try:
        await start_bot()
    except SystemExit:
        raise
    except Exception as exc:
        LOG.error("Could not start the bot: %s", _describe_start_failure(exc))
        LOG.debug("startup traceback", exc_info=exc)
        raise SystemExit(1) from exc

    try:
        await bot.run_until_disconnected()
    finally:
        await shutdown()
        LOG.info("Bot stopped")


def run() -> None:
    asyncio.run(main())


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        LOG.info("Interrupted by user")

