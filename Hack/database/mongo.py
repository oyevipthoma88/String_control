"""MongoDB access layer.

Collections keep their historical names (``usersdb`` and ``settings``) so an
existing deployment keeps its data; ``users`` is exposed as a friendly alias.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorCollection
from pymongo.errors import DuplicateKeyError

from logger import LOGGER

LOG = LOGGER(__name__)


class Mongo:
    """Thin async wrapper around the two collections the bot needs."""

    def __init__(self, url: str, db_name: str = "HACK") -> None:
        self.client = AsyncIOMotorClient(url, serverSelectionTimeoutMS=5000, tz_aware=True)
        self.db = self.client[db_name]
        self.users: AsyncIOMotorCollection = self.db["usersdb"]
        self.settings: AsyncIOMotorCollection = self.db["settings"]

    async def ping(self) -> bool:
        try:
            await self.client.admin.command("ping")
            return True
        except Exception as exc:
            LOG.error("MongoDB ping failed: %s", exc)
            return False

    async def init_indexes(self) -> None:
        """Create the indexes the bot relies on. Safe to run on every boot."""
        await self.users.create_index("user_id", unique=True, name="user_id_unique")

    async def add_user(self, user_id: int) -> bool:
        """Insert ``user_id`` if new. Returns ``True`` when the user is new."""
        if not user_id:
            return False
        try:
            result = await self.users.update_one(
                {"user_id": int(user_id)},
                {"$setOnInsert": {"user_id": int(user_id), "joined_at": time.time()}},
                upsert=True,
            )
        except DuplicateKeyError:
            return False
        return result.upserted_id is not None

    async def is_user(self, user_id: int) -> bool:
        return await self.users.find_one({"user_id": int(user_id)}, {"_id": 1}) is not None

    async def count_users(self) -> int:
        return await self.users.count_documents({})

    async def get_users(self, batch: int = 1000) -> AsyncIterator[int]:
        """Yield every known user id without loading the whole collection."""
        cursor = self.users.find({}, {"user_id": 1}).batch_size(batch)
        async for doc in cursor:
            user_id = doc.get("user_id")
            if user_id is not None:
                yield int(user_id)

    async def get_settings(self) -> dict[str, object]:
        return {doc["_id"]: doc.get("value") async for doc in self.settings.find({})}

    async def set_setting(self, key: str, value: object) -> None:
        await self.settings.update_one(
            {"_id": key}, {"$set": {"value": value}}, upsert=True
        )

    async def delete_setting(self, key: str) -> None:
        await self.settings.delete_one({"_id": key})

    def close(self) -> None:
        self.client.close()
