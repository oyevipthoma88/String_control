"""Logging setup shared by the bot and the plugins."""

from __future__ import annotations

import logging
import os

LOG_FORMAT = "[%(asctime)s - %(levelname)s] - %(name)s : %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_configured = False


class AsyncioNoiseFilter(logging.Filter):
    """Drop the shutdown noise asyncio emits when tasks are cancelled."""

    _NOISE = (
        "Task was destroyed but it is pending!",
        "SSL error in data received",
    )

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        return not any(noise in message for noise in self._NOISE)


def setup_logging(level: str | int | None = None) -> None:
    """Configure root logging once. Safe to call repeatedly."""
    global _configured
    resolved: str | int = level or os.getenv("LOG_LEVEL", "INFO")
    if isinstance(resolved, str):
        resolved = getattr(logging, resolved.upper(), logging.INFO)

    if _configured:
        logging.getLogger().setLevel(resolved)
        return

    logging.basicConfig(format=LOG_FORMAT, datefmt=DATE_FORMAT, level=resolved)
    logging.getLogger("asyncio").addFilter(AsyncioNoiseFilter())
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.captureWarnings(True)
    _configured = True


setup_logging()


def LOGGER(name: str) -> logging.Logger:
    return logging.getLogger(name)
