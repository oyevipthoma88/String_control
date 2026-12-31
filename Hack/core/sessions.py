"""In-memory cache for validated user session strings.

Sessions are sensitive, so they live only in RAM, expire quickly and the store
is bounded so a busy bot cannot be pushed into swapping.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Callable

import env

DEFAULT_TTL = env.SESSION_TTL
MAX_ENTRIES = 5000

#: Injectable clock so tests can travel in time without sleeping.
_now: Callable[[], float] = time.monotonic

_cache: OrderedDict[int, tuple[str, float]] = OrderedDict()


def _purge(now: float, ttl: int | None = None) -> None:
    limit = DEFAULT_TTL if ttl is None else ttl
    expired = [uid for uid, (_, ts) in _cache.items() if now - ts > limit]
    for uid in expired:
        _cache.pop(uid, None)
    while len(_cache) > MAX_ENTRIES:
        _cache.popitem(last=False)


def get(uid: int | None, ttl: int | None = None) -> str | None:
    """Return a cached session for ``uid`` or ``None`` when absent/expired."""
    if uid is None:
        return None
    now = _now()
    _purge(now, ttl)
    item = _cache.get(uid)
    return item[0] if item else None


def set(uid: int | None, session: str) -> None:
    """Store ``session`` for ``uid``, refreshing its TTL."""
    if uid is None or not session:
        return
    _cache[uid] = (session, _now())
    _cache.move_to_end(uid)
    _purge(_now())


def clear(uid: int | None) -> None:
    if uid is not None:
        _cache.pop(uid, None)


def clear_all() -> None:
    _cache.clear()


def size() -> int:
    _purge(_now())
    return len(_cache)
