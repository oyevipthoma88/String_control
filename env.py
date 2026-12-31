"""Runtime configuration.

Values are read from the environment (optionally from a local ``.env`` file)
and parsed once into a frozen :class:`Config` object. Parsing is a pure
function of a mapping, so it can be unit tested without touching ``os.environ``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

try:  # python-dotenv is optional at import time
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover - only when dotenv is not installed
    pass


class ConfigError(ValueError):
    """Raised when the environment contains missing or malformed values."""


_SEPARATORS = re.compile(r"[\s,]+")
_TRUE = frozenset({"1", "true", "yes", "on", "y", "t"})


def _raw(environ: Mapping[str, Any], name: str, default: str = "") -> str:
    value = environ.get(name, default)
    return default if value is None else str(value).strip()


def _as_int(environ: Mapping[str, Any], name: str, default: int = 0) -> int:
    raw = _raw(environ, name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _as_float(environ: Mapping[str, Any], name: str, default: float) -> float:
    raw = _raw(environ, name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


def parse_id_list(raw: str, name: str = "SUDOERS") -> frozenset[int]:
    """Parse a space or comma separated list of numeric Telegram IDs."""
    ids: set[int] = set()
    for token in _SEPARATORS.split(raw.strip()):
        if not token:
            continue
        try:
            ids.add(int(token))
        except ValueError as exc:
            raise ConfigError(f"{name} has a non-numeric entry: {token!r}") from exc
    return frozenset(ids)


def parse_disabled(raw: str) -> frozenset[str]:
    """Parse ``DISABLED`` into upper-case menu letters (A-P)."""
    return frozenset(token.upper() for token in _SEPARATORS.split(raw.strip()) if token)


@dataclass(frozen=True)
class Config:
    """Validated bot configuration."""

    api_id: int = 0
    api_hash: str = ""
    bot_token: str = ""
    bot_session: str = ""
    sudoers: frozenset[int] = frozenset()
    mongo_url: str = ""
    mongo_db: str = "HACK"
    log_group_id: int = 0
    must_join: str = ""
    must_join_2: str = ""
    start_pic: str = ""
    disabled: frozenset[str] = frozenset()
    session_ttl: int = 3600
    log_level: str = "INFO"
    broadcast_delay: float = 1.0
    action_delay: float = 1.0
    invite_limit: int = 150
    http_timeout: float = 15.0
    max_media_bytes: int = 8 * 1024 * 1024

    def is_owner(self, user_id: int | None) -> bool:
        return user_id is not None and int(user_id) in self.sudoers

    def problems(self) -> list[str]:
        """Return human readable descriptions of fatal configuration issues."""
        issues: list[str] = []
        if not self.api_id:
            issues.append("API_ID is missing (get it from my.telegram.org)")
        if not self.api_hash:
            issues.append("API_HASH is missing (get it from my.telegram.org)")
        if not self.bot_token:
            issues.append("BOT_TOKEN is missing (create a bot with @BotFather)")
        if self.api_id and not 0 < self.api_id < 2**31:
            issues.append("API_ID is out of range")
        if self.session_ttl < 60:
            issues.append("SESSION_TTL must be at least 60 seconds")
        return issues

    def require(self) -> Config:
        issues = self.problems()
        if issues:
            raise ConfigError("; ".join(issues))
        return self


def from_env(environ: Mapping[str, Any] | None = None) -> Config:
    """Build a :class:`Config` from a mapping (``os.environ`` by default)."""
    env = os.environ if environ is None else environ
    return Config(
        api_id=_as_int(env, "API_ID"),
        api_hash=_raw(env, "API_HASH"),
        bot_token=_raw(env, "BOT_TOKEN"),
        bot_session=re.sub(r"\s+", "", _raw(env, "BOT_SESSION")),
        sudoers=parse_id_list(_raw(env, "SUDOERS")),
        mongo_url=_raw(env, "MONGO_URL"),
        mongo_db=_raw(env, "MONGO_DB") or "HACK",
        log_group_id=_as_int(env, "LOG_GROUP_ID"),
        must_join=_raw(env, "MUST_JOIN"),
        must_join_2=_raw(env, "MUST_JOIN_2"),
        start_pic=_raw(env, "START_PIC"),
        disabled=parse_disabled(_raw(env, "DISABLED")),
        session_ttl=_as_int(env, "SESSION_TTL", 3600),
        log_level=(_raw(env, "LOG_LEVEL") or "INFO").upper(),
        broadcast_delay=_as_float(env, "BROADCAST_DELAY", 1.0),
        action_delay=_as_float(env, "ACTION_DELAY", 1.0),
        invite_limit=_as_int(env, "INVITE_LIMIT", 150),
        http_timeout=_as_float(env, "HTTP_TIMEOUT", 15.0),
        max_media_bytes=_as_int(env, "MAX_MEDIA_BYTES", 8 * 1024 * 1024),
    )


# Module level snapshot used by the rest of the code base. Importing this module
# never exits: ``Config.require()`` is called by the bot bootstrap so tests and
# tooling can import the package without secrets.
CONFIG: Config = from_env()

API_ID: int = CONFIG.api_id
API_HASH: str = CONFIG.api_hash
BOT_TOKEN: str = CONFIG.bot_token
BOT_SESSION: str = CONFIG.bot_session
SUDOERS: list[int] = sorted(CONFIG.sudoers)
MONGO_URL: str = CONFIG.mongo_url
MONGO_DB: str = CONFIG.mongo_db
LOG_GROUP_ID: int = CONFIG.log_group_id
MUST_JOIN: str = CONFIG.must_join
MUST_JOIN_2: str = CONFIG.must_join_2
START_PIC: str = CONFIG.start_pic
DISABLED: list[str] = sorted(CONFIG.disabled)
SESSION_TTL: int = CONFIG.session_ttl
LOG_LEVEL: str = CONFIG.log_level
