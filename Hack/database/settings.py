"""Bot settings stored in MongoDB with a short lived read cache.

The cache keeps the hot paths (maintenance flag, start text) off the database
while still letting an owner see changes within a few seconds.
"""

from __future__ import annotations

import time
from typing import Any

from logger import LOGGER

LOG = LOGGER(__name__)

CACHE_TTL = 30.0

DEFAULTS: dict[str, Any] = {
    "START_PIC": "",
    "START_TEXT": "",
    "SUPPORT": "",
    "MUST_JOIN": "",
    "MUST_JOIN_2": "",
    "MAINTENANCE": "off",
}

_cache: dict[str, tuple[Any, float]] = {}


def invalidate(key: str | None = None) -> None:
    if key is None:
        _cache.clear()
    else:
        _cache.pop(key, None)


def _collection():
    from Hack.database import DB

    return None if DB is None else DB.settings


async def get(key: str, default: Any = None) -> Any:
    cached = _cache.get(key)
    now = time.monotonic()
    if cached and now - cached[1] < CACHE_TTL:
        return cached[0]

    fallback = DEFAULTS.get(key, default)
    collection = _collection()
    if collection is None:
        _cache[key] = (fallback, now)
        return fallback
    try:
        doc = await collection.find_one({"_id": key})
    except Exception as exc:
        LOG.warning("settings read failed for %s: %s", key, exc)
        return fallback
    value = fallback if doc is None else doc.get("value", fallback)
    _cache[key] = (value, now)
    return value


async def get_bool(key: str, default: bool = False) -> bool:
    value = await get(key)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "on", "true", "yes", "enabled"}


async def set(key: str, value: Any) -> None:
    _cache[key] = (value, time.monotonic())
    collection = _collection()
    if collection is None:
        LOG.debug("no database, %s kept in memory only", key)
        return
    try:
        await collection.update_one({"_id": key}, {"$set": {"value": value}}, upsert=True)
    except Exception as exc:
        LOG.error("settings write failed for %s: %s", key, exc)
        raise


async def reset(key: str) -> None:
    invalidate(key)
    collection = _collection()
    if collection is None:
        return
    try:
        await collection.delete_one({"_id": key})
    except Exception as exc:
        LOG.error("settings reset failed for %s: %s", key, exc)


async def all() -> dict[str, Any]:
    """Return every setting, defaults included, with cached values applied."""
    values = dict(DEFAULTS)
    values.update({key: value for key, (value, _) in _cache.items()})
    collection = _collection()
    if collection is not None:
        try:
            async for doc in collection.find({}):
                values[doc["_id"]] = doc.get("value")
        except Exception as exc:
            LOG.warning("settings dump failed: %s", exc)
    return values
