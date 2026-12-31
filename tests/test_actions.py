"""Action flows exercised against an in-process fake Telegram client.

Telegram itself cannot be reached from CI, so the transport is replaced by a
small object that behaves like ``TelegramClient`` for the few methods the
actions use. The action code under test is the real implementation.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
from telethon.tl.functions.channels import InviteToChannelRequest, LeaveChannelRequest

import env
from Hack.core import sessions
from Hack.core.session_utils import to_telethon
from Hack.functions import func
from session_fixtures import telethon_session


class FakeFlood(Exception):
    def __init__(self, seconds: int) -> None:
        super().__init__("flood")
        self.seconds = seconds


def user(user_id: int, *, bot: bool = False, deleted: bool = False):
    return SimpleNamespace(id=user_id, bot=bot, deleted=deleted)


class FakeMessage:
    def __init__(self, text: str) -> None:
        self.text = text
        self.deleted = False

    async def delete(self) -> None:
        self.deleted = True


class FakeConversation:
    def __init__(self, chat_id: int = 555, replies=()) -> None:
        self.chat_id = chat_id
        self._replies = list(replies)
        self.sent: list[str] = []

    async def send_message(self, text, **_kwargs):
        self.sent.append(text)
        return FakeMessage(text)

    async def get_response(self, timeout=None):
        if not self._replies:
            raise asyncio.TimeoutError
        return FakeMessage(self._replies.pop(0))


class FakeClient:
    def __init__(
        self,
        *,
        me_id: int = 1,
        participants=(),
        admins=(),
        dialogs=(),
        fail_permissions=(),
        flood_once=(),
        fail_send=(),
        fail_invite_batch: bool = False,
        fail_leave=(),
        authorized: bool = True,
        bot_account: bool = False,
    ) -> None:
        self.me_id = me_id
        self.participants = list(participants)
        self.admins = list(admins)
        self.dialogs = list(dialogs)
        self.fail_permissions = set(fail_permissions)
        self.flood_once = set(flood_once)
        self.fail_send = set(fail_send)
        self.fail_invite_batch = fail_invite_batch
        self.fail_leave = set(fail_leave)
        self.authorized = authorized
        self.bot_account = bot_account
        self.session = SimpleNamespace(dc_id=2)
        self.removed: list[int] = []
        self.requests: list[object] = []
        self.sent: list[int] = []
        self._flooded: set[int] = set()

    async def get_me(self):
        return SimpleNamespace(
            id=self.me_id,
            first_name="Test",
            last_name="User",
            username="tester",
            phone="15550000000",
            bot=self.bot_account,
            premium=False,
        )

    async def is_user_authorized(self) -> bool:
        return self.authorized

    def iter_participants(self, _peer, filter=None, aggressive=False):
        from telethon.tl.types import ChannelParticipantsAdmins

        source = self.admins if filter is ChannelParticipantsAdmins else self.participants

        async def generator():
            for member in source:
                yield member

        return generator()

    async def edit_permissions(self, _peer, user_id, view_messages=False):
        if user_id in self.flood_once and user_id not in self._flooded:
            self._flooded.add(user_id)
            raise FakeFlood(1)
        if user_id in self.fail_permissions:
            raise RuntimeError("cannot restrict this user")
        self.removed.append(user_id)

    def iter_dialogs(self):
        dialogs = self.dialogs

        async def generator():
            for dialog in dialogs:
                yield dialog

        return generator()

    async def get_input_entity(self, entity):
        return entity

    async def send_message(self, chat_id, _text, **_kwargs):
        if chat_id in self.fail_send:
            raise RuntimeError("blocked by user")
        self.sent.append(chat_id)

    async def __call__(self, request):
        self.requests.append(request)
        if isinstance(request, InviteToChannelRequest):
            # A batch invite can be rejected while single invites still work.
            if self.fail_invite_batch and len(request.users) > 1:
                raise RuntimeError("batch rejected")
        if isinstance(request, LeaveChannelRequest) and request.channel in self.fail_leave:
            raise RuntimeError("cannot leave")
        return SimpleNamespace(chats=[])

    async def log_out(self) -> bool:
        return True


@pytest.fixture
def fast_env(monkeypatch):
    """Remove sleeps so the loops run instantly."""
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(
        env, "CONFIG", replace(env.CONFIG, action_delay=0, broadcast_delay=0)
    )
    sessions.clear_all()
    yield
    sessions.clear_all()


def use_client(monkeypatch, client: FakeClient) -> FakeClient:
    @asynccontextmanager
    async def factory(_session):
        yield client

    monkeypatch.setattr(func, "user_client", factory)
    return client


async def _no_sleep(*_args, **_kwargs):
    return None


# ---------------------------------------------------------------------------
# ban_all
# ---------------------------------------------------------------------------
async def test_ban_all_skips_self_and_admins_and_counts_failures(monkeypatch, fast_env):
    client = FakeClient(
        me_id=1,
        participants=[user(1), user(2), user(3), user(4), user(5)],
        admins=[user(2)],
        fail_permissions={5},
    )
    use_client(monkeypatch, client)

    result = await func.ban_all("session", "@group")

    assert client.removed == [3, 4]
    assert result.counters == {"banned": 2, "skipped": 2, "failed": 1}
    assert "Removed: <code>2</code>" in result.summary


async def test_ban_all_retries_after_flood_wait(monkeypatch, fast_env):
    client = FakeClient(participants=[user(2)], flood_once={2})
    use_client(monkeypatch, client)

    result = await func.ban_all("session", "-100123")

    assert client.removed == [2]
    assert result.counters["banned"] == 1


async def test_ban_all_reports_progress(monkeypatch, fast_env):
    updates: list[str] = []

    async def notify(text):
        updates.append(text)

    client = FakeClient(participants=[user(index) for index in range(2, 80)])
    use_client(monkeypatch, client)

    await func.ban_all("session", "@group", notify=notify)
    assert updates


# ---------------------------------------------------------------------------
# leave_all
# ---------------------------------------------------------------------------
def dialog(chat_id: int, *, group=True, channel=True, user_chat=False):
    return SimpleNamespace(
        id=chat_id, is_group=group, is_channel=channel, is_user=user_chat, entity=chat_id
    )


async def test_leave_all_skips_the_log_group_and_counts_failures(monkeypatch, fast_env):
    monkeypatch.setattr(env, "LOG_GROUP_ID", -100777)
    client = FakeClient(dialogs=[dialog(10), dialog(-100777), dialog(11)], fail_leave={11})
    use_client(monkeypatch, client)

    result = await func.leave_all("session")

    assert result.counters == {"left": 1, "failed": 1}
    assert all(
        not (isinstance(request, LeaveChannelRequest) and request.channel == -100777)
        for request in client.requests
    )


# ---------------------------------------------------------------------------
# broadcast_many
# ---------------------------------------------------------------------------
async def test_broadcast_counts_success_and_failure(monkeypatch, fast_env):
    client = FakeClient(fail_send={2})
    use_client(monkeypatch, client)

    result = await func.broadcast_many("session", [1, 2, 3], "hello")

    assert result.counters == {"sent": 2, "failed": 1}
    assert client.sent == [1, 3]


async def test_broadcast_handles_empty_target_list(monkeypatch, fast_env):
    use_client(monkeypatch, FakeClient())
    result = await func.broadcast_many("session", [], "hello")
    assert result.counters == {"sent": 0, "failed": 0}


# ---------------------------------------------------------------------------
# scrape_and_invite
# ---------------------------------------------------------------------------
async def test_scrape_skips_bots_and_respects_limit(monkeypatch, fast_env):
    client = FakeClient(
        participants=[user(2), user(3, bot=True), user(4), user(5)],
    )
    use_client(monkeypatch, client)

    result = await func.scrape_and_invite("session", "@source", "@dest", limit=2)

    invites = [request for request in client.requests if isinstance(request, InviteToChannelRequest)]
    assert len(invites) == 1
    assert invites[0].users == [2, 4]
    assert result.counters["added"] == 2


async def test_scrape_falls_back_to_individual_invites(monkeypatch, fast_env):
    client = FakeClient(participants=[user(2), user(3)], fail_invite_batch=True)
    use_client(monkeypatch, client)

    result = await func.scrape_and_invite("session", "@source", "@dest")

    invites = [request for request in client.requests if isinstance(request, InviteToChannelRequest)]
    assert len(invites) == 3  # one rejected batch + two single invites
    assert result.counters["added"] == 2


# ---------------------------------------------------------------------------
# Session preparation
# ---------------------------------------------------------------------------
async def test_prepare_session_accepts_a_valid_pyrogram_string(monkeypatch, fast_env):
    use_client(monkeypatch, FakeClient())
    health, joined = await func.prepare_session(telethon_session())
    assert health.ok is True
    assert health.dc_id == 2
    assert joined == []


async def test_prepare_session_rejects_logged_out_sessions(monkeypatch, fast_env):
    use_client(monkeypatch, FakeClient(authorized=False))
    health, _ = await func.prepare_session(telethon_session())
    assert health.ok is False
    assert "logged out" in health.reason


async def test_prepare_session_rejects_bot_accounts(monkeypatch, fast_env):
    use_client(monkeypatch, FakeClient(bot_account=True))
    health, _ = await func.prepare_session(telethon_session())
    assert health.ok is False
    assert "bot session" in health.reason


async def test_prepare_session_rejects_garbage():
    health, joined = await func.prepare_session("nope")
    assert health.ok is False
    assert joined == []


# ---------------------------------------------------------------------------
# ask_session (conversation UX)
# ---------------------------------------------------------------------------
async def test_ask_session_reports_invalid_strings(fast_env):
    conv = FakeConversation(replies=["definitely not a session"])
    assert await func.ask_session(conv) is None
    assert any("Invalid session" in text for text in conv.sent)


async def test_ask_session_cancels_on_command(fast_env):
    conv = FakeConversation(replies=["/cancel"])
    assert await func.ask_session(conv) is None
    assert any("Cancelled" in text for text in conv.sent)


async def test_ask_session_times_out(fast_env):
    conv = FakeConversation(replies=[])
    assert await func.ask_session(conv) is None
    assert any("Timed out" in text for text in conv.sent)


async def test_ask_session_caches_and_reuses(monkeypatch, fast_env):
    use_client(monkeypatch, FakeClient())
    raw = telethon_session()
    conv = FakeConversation(replies=[raw])
    assert await func.ask_session(conv) == raw
    assert sessions.get(conv.chat_id) == to_telethon(raw)

    conv.sent.clear()
    assert await func.ask_session(conv) == raw
    assert conv.sent == []  # served from cache, no new prompt


async def test_forget_session_clears_cache(fast_env):
    sessions.set(1, "abc")
    func.forget_session(1)
    assert sessions.get(1) is None


# ---------------------------------------------------------------------------
# Leaving basic groups vs channels
# ---------------------------------------------------------------------------
class PeerClient:
    """Fake client that returns the *real* input peer types."""

    def __init__(self) -> None:
        self.requests: list[object] = []

    async def get_input_entity(self, entity):
        from telethon.tl.types import InputPeerChannel, InputPeerChat, InputPeerUser

        if entity == "me":
            return InputPeerUser(user_id=1, access_hash=0)
        if isinstance(entity, int) and entity > 0:
            return InputPeerChat(chat_id=entity)
        if isinstance(entity, int):
            return InputPeerChannel(channel_id=abs(entity), access_hash=0)
        return entity

    async def __call__(self, request):
        self.requests.append(request)
        return SimpleNamespace()


async def test_leave_uses_delete_chat_user_for_basic_groups():
    from telethon.tl.functions.messages import DeleteChatUserRequest

    client = PeerClient()
    await func._leave(client, 12345)

    assert len(client.requests) == 1
    assert isinstance(client.requests[0], DeleteChatUserRequest)
    assert client.requests[0].chat_id == 12345
    assert client.requests[0].user_id.user_id == 1


async def test_leave_uses_leave_channel_for_supergroups():
    from telethon.tl.types import InputPeerChannel

    client = PeerClient()
    await func._leave(client, -1001234567890)

    assert len(client.requests) == 1
    assert isinstance(client.requests[0], LeaveChannelRequest)
    assert isinstance(client.requests[0].channel, InputPeerChannel)
