"""Error reporting: log locally and forward a redacted copy to the log group.

Session strings and other long base64 blobs are scrubbed before anything is
sent, so a failing handler can never leak a user's credentials into the log
channel.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import traceback
from typing import Any

import env
from Hack.core.utils import esc
from logger import LOGGER

LOG = LOGGER(__name__)

MAX_LOG_TEXT = 3500
_DEDUPE_WINDOW = 120.0
_MIN_INTERVAL = 2.0

# 80+ characters of base64-ish data is treated as a secret and replaced.
_SECRETLIKE = re.compile(r"[A-Za-z0-9_\-+/=]{80,}")
_last_sent: dict[str, float] = {}
_last_at = 0.0


def sanitize(text: Any, limit: int = MAX_LOG_TEXT) -> str:
    """Redact session-like blobs and clamp the result to ``limit`` chars."""
    cleaned = _SECRETLIKE.sub("<redacted-session>", str(text))
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 3] + "..."
    return cleaned


def _bot():
    from Hack import bot  # local import to avoid an import cycle

    return bot


async def send_log(text: str) -> bool:
    """Send a redacted message to ``LOG_GROUP_ID`` with light rate limiting."""
    global _last_at

    if not env.LOG_GROUP_ID:
        return False
    payload = sanitize(text)
    now = time.monotonic()
    fingerprint = payload[:120]
    if now - _last_sent.get(fingerprint, 0.0) < _DEDUPE_WINDOW:
        return False
    if now - _last_at < _MIN_INTERVAL:
        return False
    _last_sent[fingerprint] = now
    _last_at = now
    if len(_last_sent) > 256:
        cutoff = now - _DEDUPE_WINDOW
        for key in [key for key, ts in _last_sent.items() if ts < cutoff]:
            _last_sent.pop(key, None)
    try:
        await _bot().send_message(env.LOG_GROUP_ID, payload, link_preview=False)
        return True
    except Exception as exc:  # never fail because logging failed
        LOG.debug("log group send failed: %s", exc)
        return False


async def report_error(exc: BaseException, context: str = "", user_id: int | None = None) -> None:
    """Log an exception with traceback and mirror a redacted copy to the group."""
    detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    header = f"⚠️ <b>{esc(sanitize(context or type(exc).__name__, 200))}</b>"
    if user_id:
        header += f"\nuser <code>{user_id}</code>"
    LOG.error("%s | %s", context or type(exc).__name__, exc, exc_info=exc)
    await send_log(f"{header}\n<pre>{esc(sanitize(detail))}</pre>")


class LogGroupHandler(logging.Handler):
    """Forward WARNING+ records to the configured Telegram log group."""

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno < logging.WARNING or not env.LOG_GROUP_ID:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        text = (
            f"<b>{record.levelname}</b> · {esc(record.name)}\n"
            f"<pre>{esc(sanitize(self.format(record)))}</pre>"
        )
        loop.create_task(send_log(text))


def install_log_forwarder() -> None:
    """Attach the Telegram log forwarder to the root logger once."""
    root = logging.getLogger()
    if any(isinstance(handler, LogGroupHandler) for handler in root.handlers):
        return
    handler = LogGroupHandler(level=logging.WARNING)
    handler.setFormatter(logging.Formatter("%(message)s"))
    root.addHandler(handler)
