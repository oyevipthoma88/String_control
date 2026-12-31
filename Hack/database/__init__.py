"""Database bootstrap."""

from __future__ import annotations

import env
from Hack.database.mongo import Mongo
from logger import LOGGER

LOG = LOGGER(__name__)

DB: Mongo | None = None

if env.MONGO_URL:
    try:
        DB = Mongo(env.MONGO_URL, env.MONGO_DB)
        LOG.info("MongoDB client initialised (db=%s)", env.MONGO_DB)
    except Exception as exc:  # pragma: no cover - misconfigured URL
        LOG.error("Could not initialise MongoDB: %s", exc)
        DB = None
else:
    LOG.warning("MONGO_URL not set - persistence and broadcast are disabled")


def get_db() -> Mongo | None:
    return DB
