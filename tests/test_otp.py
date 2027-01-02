"""The "D" OTP finder against a fake Telegram service chat."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import env
from Hack.functions import func
from session_fixtures import telethon_session

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def _reply(scan, minutes: int = 3) -> str:
    from Hack.plugins import callback as callback_plugin

    return callback_plugin._otp_reply(scan, minutes)


def message(
    text: str,
    minutes_ago: int = 0,
    entities=None,
    sender=func.TELEGRAM_SERVICE_ID,
    message_id: int | None = None,
):
    payload = {
        "message": text,
        "date": NOW - timedelta(minutes=minutes_ago),
        "entities": entities,
        "sender_id": sender,
    }
    if message_id is not None:
        payload["id"] = message_id
    return SimpleNamespace(**payload)


class ServiceClient:
    """Fake client that mimics the official "Telegram" service chat."""

    def __init__(self, messages=(), *, resolve=True, dialog_fallback=False, channel_resolve=False,
                 id_resolve=True):
        self.messages = list(messages)
        self.resolve = resolve
        self.dialog_fallback = dialog_fallback
        # @Telegram is the official news channel, not the service account.
        self.channel_resolve = channel_resolve
        self.id_resolve = id_resolve
        self.limit = None
        self.peer_requested = None
        self.calls = 0

    async def get_me(self):
        return SimpleNamespace(
            id=42, first_name="Test", last_name="User", username="tester", phone="15551234567"
        )

    async def get_entity(self, entity):
        if entity == func.TELEGRAM_SERVICE_ID and self.id_resolve:
            return SimpleNamespace(id=func.TELEGRAM_SERVICE_ID)
        if entity in {"Telegram", "telegram"} and self.resolve:
            channel_id = 1048909878 if self.channel_resolve else func.TELEGRAM_SERVICE_ID
            return SimpleNamespace(id=channel_id)
        raise ValueError(f"cannot resolve {entity!r}")

    def iter_dialogs(self, limit=None, folder=None):
        self.dialog_folders = getattr(self, "dialog_folders", []) + [folder]
        archived = getattr(self, "archived_dialog", False)
        # Telegram keeps archived chats in a separate list: the default call
        # (folder=None) and folder=0 never return them.
        visible = folder == 1 if archived else folder in (None, 0)
        dialogs = (
            [SimpleNamespace(id=func.TELEGRAM_SERVICE_ID, entity=SimpleNamespace(id=777000))]
            if self.dialog_fallback and visible
            else []
        )

        async def generator():
            for dialog in dialogs:
                yield dialog

        return generator()

    def iter_messages(self, peer, limit=None):
        self.limit = limit
        self.peer_requested = peer
        self.calls = getattr(self, "calls", 0) + 1
        messages = self.messages

        async def generator():
            for item in messages:
                yield item

        return generator()


@pytest.fixture
def scan_env(monkeypatch):
    monkeypatch.setattr(
        env, "CONFIG", replace(env.CONFIG, action_delay=0, broadcast_delay=0)
    )
    func._CODE_CACHE.clear()
    func._SESSION_CLIENTS.clear()
    for task in list(func._WATCHERS.values()):
        task.cancel()
    func._WATCHERS.clear()
    yield monkeypatch
    for task in list(func._WATCHERS.values()):
        task.cancel()
    func._WATCHERS.clear()
    func._SESSION_CLIENTS.clear()
    func._CODE_CACHE.clear()


def use_client(monkeypatch, client) -> None:
    @asynccontextmanager
    async def factory(_session):
        yield client

    monkeypatch.setattr(func, "user_client", factory)


async def test_finds_six_and_five_digit_codes_newest_first(scan_env):
    client = ServiceClient(
        [
            message("Login code: 481920. Do not give this code to anyone!", minutes_ago=1),
            message("Some old service notice", minutes_ago=5),
            message("Login code: 12345", minutes_ago=9),
        ]
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())

    assert scan.found is True
    assert scan.peer_found is True
    assert scan.scanned == 3
    assert [code for code, _date, _raw in scan.codes] == ["481920", "12345"]
    assert scan.codes[0][1] == NOW - timedelta(minutes=1)


async def test_code_is_found_inside_a_spoiler_entity(scan_env):
    class Spoiler:
        offset = 12
        length = 6

    client = ServiceClient(
        [message("Login code: 513425. Do not share", minutes_ago=1, entities=[Spoiler()])]
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())
    assert [code for code, _d, _r in scan.codes] == ["513425"]


async def test_ip_address_is_never_reported_as_a_code(scan_env):
    client = ServiceClient(
        [
            message("New login from 5.19.71.3 at 18:31", minutes_ago=0, message_id=800),
            message("Login code: 271233. Do not give this code to anyone", minutes_ago=1, message_id=799),
        ]
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())

    assert [code for code, _d, _r in scan.codes] == ["271233"]


async def test_keyword_code_beats_a_newer_loose_number(scan_env):
    client = ServiceClient(
        [
            message("Security notice: session id 768194 ended", minutes_ago=0, message_id=900),
            message("Login code: 271233. Do not give this code to anyone", minutes_ago=5, message_id=880),
        ]
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())

    assert [code for code, _d, _r in scan.codes] == ["271233"]


@pytest.mark.parametrize(
    "fresh_text",
    [
        "Код для входа: 513425",
        "Ваш код для входа в Telegram: 513425",
        "Código de inicio de sesión: 513425",
        "513425",
        "513425 is your Telegram login code",
    ],
)
async def test_fresh_code_wins_even_when_it_is_not_english_keyword_anchored(scan_env, fresh_text):
    """A code in another language, or a bare code, must never lose to an older English one."""
    client = ServiceClient(
        [
            message(fresh_text, minutes_ago=0, message_id=900),
            message("Login code: 293181", minutes_ago=55, message_id=850),
        ]
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())

    assert scan.codes[0][0] == "513425"
    assert scan.codes[0][1] == NOW
    assert "293181" in [code for code, _d, _r in scan.codes]


async def test_duplicate_codes_are_reported_once(scan_env):
    client = ServiceClient(
        [
            message("Login code: 777888", minutes_ago=1),
            message("Login code: 777888", minutes_ago=2),
        ]
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())
    assert [code for code, _d, _r in scan.codes] == ["777888"]


async def test_grouped_and_unicode_codes_are_found(scan_env):
    client = ServiceClient(
        [
            message("Login code: 123 456", minutes_ago=1),
            message("Login code: \u0669\u0668\u0667\u0666\u0665\u0664", minutes_ago=2),
        ]
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())
    assert {code for code, _d, _r in scan.codes} == {"123456", "987654"}


async def test_no_codes_still_reports_how_many_messages_were_scanned(scan_env):
    client = ServiceClient([message("Nothing to see here", minutes_ago=1)])
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())

    assert scan.codes == []
    assert scan.found is False
    assert scan.scanned == 1
    assert scan.peer_found is True


async def test_scan_looks_deep_into_the_service_chat(scan_env):
    client = ServiceClient([])
    use_client(scan_env, client)

    await func.recent_otp_codes(telethon_session())
    assert client.limit == 100


async def test_peer_fallback_uses_dialogs(scan_env):
    client = ServiceClient([message("Login code: 556677")], resolve=False, dialog_fallback=True)
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())
    assert [code for code, _d, _r in scan.codes] == ["556677"]


async def test_missing_service_chat_is_explained_not_raised(scan_env):
    client = ServiceClient([], resolve=False, dialog_fallback=False, id_resolve=False)
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())
    assert scan.peer_found is False
    assert "Telegram" in scan.note
    assert scan.codes == []


async def test_service_account_is_not_confused_with_the_telegram_channel(scan_env):
    client = ServiceClient(
        [message("Login code: 513425", minutes_ago=1)],
        resolve=True,
        channel_resolve=True,
        id_resolve=False,
        dialog_fallback=True,
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())

    assert scan.peer_found is True
    assert scan.peer_id == func.TELEGRAM_SERVICE_ID
    assert client.peer_requested.id == func.TELEGRAM_SERVICE_ID
    assert [code for code, _d, _r in scan.codes] == ["513425"]


async def test_channel_username_alone_is_not_accepted(scan_env):
    client = ServiceClient(
        [message("Login code: 513425", minutes_ago=1)],
        resolve=True,
        channel_resolve=True,
        id_resolve=False,
        dialog_fallback=False,
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())

    assert scan.peer_found is False
    assert "777000" in scan.note
    assert client.peer_requested is None


async def test_scan_reports_account_and_masked_previews(scan_env):
    client = ServiceClient(
        [
            message("Login code: 481920", minutes_ago=1),
            message("Your account 555 is now logged in from 1.2.3.4", minutes_ago=2),
        ]
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())

    assert "Test User" in scan.account
    assert "@tester" in scan.account
    assert "+15551234567" in scan.account
    assert len(scan.samples) == 2
    assert all(not any(ch.isdigit() for ch in sample) for sample in scan.samples)
    assert scan.digit_messages == 2


async def test_messages_without_text_are_skipped(scan_env):
    client = ServiceClient(
        [
            SimpleNamespace(message=None, text=None, date=NOW, sender_id=777000),
            SimpleNamespace(message=None, text="Login code: 314159", date=NOW, sender_id=777000),
        ]
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())
    assert [code for code, _d, _r in scan.codes] == ["314159"]
    assert scan.scanned == 2


# ---------------------------------------------------------------------------
# End-to-end: pressing "D"
# ---------------------------------------------------------------------------
class FakeStatus:
    def __init__(self) -> None:
        self.text = ""

    async def edit(self, text, **_kwargs):
        self.text = text


class FakeConv:
    def __init__(self) -> None:
        self.status = None
        self.sent: list[str] = []
        # what the user "types" when D asks to verify a code
        self.answer_text: str | None = None

    async def send_message(self, text, **_kwargs):
        self.sent.append(text)
        self.status = FakeStatus()
        self.status.text = text
        # the first message is the status that every update edits in place
        if not hasattr(self, "first"):
            self.first = self.status
        return self.status

    async def get_response(self, timeout=None):
        if self.answer_text is None:
            raise asyncio.TimeoutError
        return SimpleNamespace(text=self.answer_text, delete=self._noop)

    async def _noop(self):
        return None


class FakeEvent:
    def __init__(self) -> None:
        self.chat_id = 500
        self.sender_id = 500

    async def answer(self, *_args, **_kwargs):
        return None

    async def get_sender(self):
        return None


async def _session():
    return telethon_session()


REAL_MESSAGE = (
    "Login code: 513425. Do not give this code to anyone, even if they say they "
    "are from Telegram!\n\n"
    "\u2757\ufe0fThis code can be used to log in to your Telegram account. "
    "We never ask it for anything else.\n\n"
    "If you didn't request this code by trying to log in on another device, "
    "simply ignore this message."
)


async def test_is_service_message_handles_from_id_peer():
    class FromPeer:
        user_id = 777000

    assert func._is_service_message(SimpleNamespace(sender_id=777000)) is True
    assert func._is_service_message(SimpleNamespace(sender_id=777000, from_id=None)) is True
    assert func._is_service_message(SimpleNamespace(from_id=FromPeer())) is True
    assert func._is_service_message(SimpleNamespace(sender_id=123)) is False
    assert func._is_service_message(SimpleNamespace()) is False


def fresh_message(text: str, minutes_ago: int = 0, message_id: int | None = 1000):
    payload = {
        "message": text,
        "date": datetime.now(timezone.utc) - timedelta(minutes=minutes_ago),
        "entities": None,
        "sender_id": func.TELEGRAM_SERVICE_ID,
    }
    if message_id is not None:
        payload["id"] = message_id
    return SimpleNamespace(**payload)


def _press_d(monkeypatch, conv):
    from Hack.plugins import callback as callback_plugin

    monkeypatch.setattr(callback_plugin, "ask_session", lambda c: _session())
    monkeypatch.setattr(callback_plugin, "WAIT_FOR_CODE_SECONDS", 0)
    monkeypatch.setattr(
        callback_plugin, "start_watcher", lambda _session, notify=None: None
    )

    @asynccontextmanager
    async def conversation(_chat_id):
        yield conv

    monkeypatch.setattr(callback_plugin.bot, "conversation", conversation)
    return callback_plugin


async def test_service_chat_is_found_when_it_is_archived(scan_env):
    client = ServiceClient(
        [message("Login code: 513425", minutes_ago=1)],
        resolve=False,
        id_resolve=False,
        dialog_fallback=True,
    )
    client.archived_dialog = True
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())

    assert scan.peer_found is True
    assert 1 in client.dialog_folders
    assert [code for code, _d, _r in scan.codes] == ["513425"]


async def test_pressing_d_shows_the_chat_contents_when_no_new_code_arrived(scan_env, monkeypatch):
    client = ServiceClient(
        [
            message("New device login. Session id 918273", minutes_ago=0, message_id=900),
            message("Login code: 293181", minutes_ago=55, message_id=850),
        ]
    )
    use_client(scan_env, client)
    conv = FakeConv()
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    assert "koi naya code nahi aaya" in conv.first.text
    assert "777000 chat ke newest messages" in conv.first.text
    assert "918273" not in conv.first.text
    assert "######" in conv.first.text


async def test_pressing_d_shows_only_the_latest_code(scan_env, monkeypatch):
    client = ServiceClient(
        [
            fresh_message("Login code: 513425", minutes_ago=0, message_id=900),
            message("Login code: 132025", minutes_ago=60 * 24 * 300, message_id=800),
            message("Login code: 293181", minutes_ago=9, message_id=850),
        ]
    )
    use_client(scan_env, client)
    conv = FakeConv()
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    assert "<pre>5 1 3 4 2 5</pre>" in conv.first.text
    assert "513425" in conv.first.text
    assert "Older codes" not in conv.first.text
    assert "chat <code>" not in conv.first.text
    assert "132025" not in conv.first.text
    assert "293181" not in conv.first.text
    assert "Purana code" not in conv.first.text


async def test_latest_code_wins_even_when_the_older_one_has_a_later_timestamp(scan_env):
    client = ServiceClient(
        [
            message("Login code: 111111", minutes_ago=1, message_id=10),
            message("Login code: 222222", minutes_ago=30, message_id=11),
        ]
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())

    assert [code for code, _d, _r in scan.codes] == ["222222", "111111"]


async def test_wait_loop_picks_up_a_code_that_arrives_late(scan_env, monkeypatch):
    class LateClient(ServiceClient):
        def __init__(self):
            super().__init__([message("Login code: 111111", minutes_ago=600, message_id=10)])
            self.polls = 0

        def iter_messages(self, peer, limit=None):
            self.peer_requested = peer
            self.polls += 1
            late = self.polls > 1

            async def gen():
                if late:
                    yield fresh_message("Login code: 777888", message_id=99)
                for item in self.messages:
                    yield item

            return gen()

    client = LateClient()
    use_client(scan_env, client)
    monkeypatch.setattr(func, "POLL_SECONDS", 0)

    scan = await func.recent_otp_codes(
        telethon_session(), wait_seconds=1, fresh_seconds=120
    )

    assert scan.codes[0][0] == "777888"
    assert client.polls >= 2


async def test_settle_window_is_skipped_when_disabled(scan_env, monkeypatch):
    client = ServiceClient([fresh_message("Login code: 513425", message_id=900)])
    use_client(scan_env, client)
    monkeypatch.setattr(func, "POLL_SECONDS", 0)

    scan = await func.recent_otp_codes(
        telethon_session(), wait_seconds=0, settle_seconds=0
    )

    assert scan.codes[0][0] == "513425"
    assert client.calls == 1


async def test_settle_window_returns_a_newer_code_that_lands_while_waiting(scan_env, monkeypatch):
    """A code requested seconds before pressing D must win over a fresh-or-not older one."""

    class SettleClient(ServiceClient):
        def __init__(self):
            super().__init__([message("Login code: 531561", minutes_ago=1, message_id=10)])
            self.polls = 0

        def iter_messages(self, peer, limit=None):
            self.peer_requested = peer
            self.calls += 1
            self.polls += 1
            late = self.polls > 1
            base = self.messages

            async def gen():
                for item in base:
                    yield item
                if late:
                    yield fresh_message("Login code: 546440", message_id=11)

            return gen()

    client = SettleClient()
    use_client(scan_env, client)
    monkeypatch.setattr(func, "POLL_SECONDS", 0)

    scan = await func.recent_otp_codes(
        telethon_session(), wait_seconds=20, settle_seconds=8
    )

    assert scan.codes[0][0] == "546440"
    assert scan.codes[0][0] != "531561"


async def test_stale_code_keeps_polling_for_the_full_wait_window(scan_env, monkeypatch):
    client = ServiceClient([message("Login code: 111111", minutes_ago=600, message_id=10)])
    use_client(scan_env, client)
    monkeypatch.setattr(func, "POLL_SECONDS", 0)

    scan = await func.recent_otp_codes(
        telethon_session(), wait_seconds=0.3, fresh_seconds=120, settle_seconds=0
    )

    assert scan.codes[0][0] == "111111"
    assert client.calls >= 2


async def test_fresh_code_returns_after_the_settle_window(scan_env, monkeypatch):
    client = ServiceClient([fresh_message("Login code: 513425", message_id=900)])
    use_client(scan_env, client)
    monkeypatch.setattr(func, "POLL_SECONDS", 0)

    started = time.monotonic()
    scan = await func.recent_otp_codes(
        telethon_session(), wait_seconds=30, fresh_seconds=120, settle_seconds=0.2
    )

    assert scan.codes[0][0] == "513425"
    assert client.calls >= 2
    # it must stop after the settle window, not wait the full 30 s
    assert time.monotonic() - started < 5


async def test_pressing_d_warns_about_an_old_code(scan_env, monkeypatch):
    client = ServiceClient([message("Login code: 132025", minutes_ago=600, message_id=5)])
    use_client(scan_env, client)
    conv = FakeConv()
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    assert "132025" in conv.first.text
    assert "naya code nahi aaya" in conv.first.text
    assert "+15551234567" in conv.first.text


async def test_pressing_d_shows_the_code_from_the_real_message(scan_env, monkeypatch):
    client = ServiceClient([fresh_message(REAL_MESSAGE, minutes_ago=0, message_id=900)])
    use_client(scan_env, client)
    conv = FakeConv()
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    assert "5 1 3 4 2 5" in conv.first.text
    assert "513425" in conv.first.text
    assert "Purana code" not in conv.first.text


async def test_pressing_d_reports_a_fresh_russian_code_not_an_old_english_one(scan_env, monkeypatch):
    client = ServiceClient(
        [
            fresh_message("Код для входа: 513425", minutes_ago=0, message_id=900),
            message("Login code: 293181", minutes_ago=55, message_id=850),
        ]
    )
    use_client(scan_env, client)
    conv = FakeConv()
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    assert "5 1 3 4 2 5" in conv.first.text
    assert "293181" not in conv.first.text
    assert "naya code nahi aaya" not in conv.first.text


async def test_pressing_d_explains_when_no_code_is_present(scan_env, monkeypatch):
    client = ServiceClient([message("Nothing here", minutes_ago=1, message_id=7)])
    use_client(scan_env, client)
    conv = FakeConv()
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    assert "Koi code nahi mila" in conv.first.text
    assert "Naya code request" in conv.first.text


async def test_pressing_d_explains_a_missing_service_chat(scan_env, monkeypatch):
    client = ServiceClient([], resolve=False, dialog_fallback=False, id_resolve=False)
    use_client(scan_env, client)
    conv = FakeConv()
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    assert "777000" in conv.first.text


async def test_live_update_delivers_a_code_the_moment_it_arrives(scan_env, monkeypatch):
    class LiveClient(ServiceClient):
        def __init__(self):
            super().__init__([message("Login code: 111111", minutes_ago=600, message_id=10)])
            self.handler = None

        def add_event_handler(self, callback, event=None):
            self.handler = callback

        def iter_messages(self, peer, limit=None):
            self.peer_requested = peer
            self.calls += 1
            if self.calls == 2 and self.handler is not None:
                pushed = fresh_message("Login code: 386474", message_id=99)
                asyncio.get_running_loop().create_task(
                    self.handler(SimpleNamespace(message=pushed))
                )
            base = self.messages

            async def gen():
                for item in base:
                    yield item

            return gen()

    client = LiveClient()
    use_client(scan_env, client)
    monkeypatch.setattr(func, "POLL_SECONDS", 0.05)

    scan = await func.recent_otp_codes(
        telethon_session(), wait_seconds=2, fresh_seconds=120
    )

    assert client.handler is not None
    assert scan.codes[0][0] == "386474"
    assert scan.fresh is True


async def test_fresh_code_reply_contains_the_whole_message_verbatim(scan_env, monkeypatch):
    from Hack.core.utils import esc as escape

    client = ServiceClient([fresh_message(REAL_MESSAGE, minutes_ago=0, message_id=900)])
    use_client(scan_env, client)
    conv = FakeConv()
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    text = conv.first.text
    assert "<pre>5 1 3 4 2 5</pre>" in text
    assert "<blockquote>" in text
    for line in REAL_MESSAGE.strip().splitlines():
        if line.strip():
            assert escape(line.strip()) in text


async def test_old_code_reply_also_shows_the_message_it_came_from(scan_env, monkeypatch):
    body = "Login code: 64553. Do not give this code to anyone, even if they say they are from Telegram!"
    client = ServiceClient([message(body, minutes_ago=90, message_id=700)])
    use_client(scan_env, client)
    conv = FakeConv()
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    text = conv.first.text
    assert "<blockquote>" in text
    assert "Do not give this code to anyone" in text


async def test_no_code_reply_still_shows_the_newest_message(scan_env, monkeypatch):
    client = ServiceClient([message("Nothing numeric here", minutes_ago=1, message_id=42)])
    use_client(scan_env, client)
    conv = FakeConv()
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    assert "Nothing numeric here" in conv.first.text


async def test_wait_progress_is_reported_while_polling(scan_env, monkeypatch):
    client = ServiceClient([message("Login code: 111111", minutes_ago=600, message_id=10)])
    use_client(scan_env, client)
    monkeypatch.setattr(func, "POLL_SECONDS", 0.01)
    ticks: list[float] = []

    async def on_wait(elapsed: float) -> None:
        ticks.append(elapsed)

    await func.recent_otp_codes(
        telethon_session(), wait_seconds=0.2, fresh_seconds=120, settle_seconds=0, on_wait=on_wait
    )

    assert ticks
    assert ticks == sorted(ticks)


async def test_a_deleted_code_is_answered_from_the_cache(scan_env):
    """Telegram deletes a login-code message once it is used; the bot must remember."""
    client = ServiceClient([fresh_message(REAL_MESSAGE, minutes_ago=0, message_id=900)])
    use_client(scan_env, client)

    first = await func.recent_otp_codes(telethon_session())
    assert [code for code, _d, _b in first.codes] == ["513425"]

    # same session, but the code message is gone and only an older code remains
    client.messages = [message("Login code: 111111", minutes_ago=90, message_id=800)]
    second = await func.recent_otp_codes(telethon_session())

    assert second.fresh is False
    assert second.cached is not None
    assert second.cached[0] == "513425"

    reply = _reply(second, minutes=3)
    assert "513425" in reply
    assert "message ab delete ho chuka hai" in reply


async def test_a_stale_cached_code_is_not_used(scan_env, monkeypatch):
    client = ServiceClient([fresh_message(REAL_MESSAGE, minutes_ago=0, message_id=900)])
    use_client(scan_env, client)
    await func.recent_otp_codes(telethon_session())

    monkeypatch.setattr(func, "CODE_CACHE_SECONDS", 0)
    client.messages = [message("Login code: 111111", minutes_ago=90, message_id=800)]
    again = await func.recent_otp_codes(telethon_session())

    assert again.cached is None


async def test_scan_reports_the_newest_message_and_the_deleted_gap(scan_env):
    client = ServiceClient(
        [
            message("@somebody", minutes_ago=0, message_id=1005),
            message("Login code: 513425", minutes_ago=30, message_id=1000),
        ]
    )
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session())

    assert scan.latest_id == 1005
    assert scan.latest_body == "@somebody"
    assert scan.newest_code_id == 1000
    assert scan.deleted_after_code == 4


def test_deleted_messages_after_the_newest_code_are_counted(scan_env):
    collector = func._Collector()
    func._collect_message(message("Login code: 513425", minutes_ago=5, message_id=1000), collector)
    func._collect_message(message("@somebody", minutes_ago=1, message_id=1005), collector)

    assert collector.newest_code_id() == 1000
    assert collector.deleted_after_code() == 4


def test_reply_warns_about_deleted_code_messages():
    scan = func.OtpScan(
        codes=[("700399", NOW - timedelta(days=1), "Login code: 700399")],
        scanned=20,
        account="Apex (+996704787850)",
        latest_id=11977,
        latest_date=NOW,
        deleted_after_code=4,
        fresh=False,
    )

    reply = _reply(scan, minutes=3)

    assert "4 message delete ho gaya" in reply
    assert "D</b> dobara dabao" in reply
    assert "otp-12" in reply
    assert "+996704787850" in reply


def test_reply_footer_names_the_session_and_the_chat_state():
    scan = func.OtpScan(
        codes=[("513425", NOW, "Login code: 513425")],
        scanned=20,
        account="Apex (+996704787850)",
        latest_id=11977,
        latest_date=NOW,
        fresh=True,
    )

    reply = _reply(scan, minutes=3)

    assert "<i>otp-12 · +996704787850 · 20 msgs · newest #11977" in reply


class HuntClient(ServiceClient):
    """Fake account whose dialogs can hold a code outside the service chat."""

    def __init__(self, messages=(), chats=()):
        super().__init__(messages)
        self.chats = list(chats)  # (dialog_id, name, [messages])

    def iter_dialogs(self, limit=None, folder=None):
        chats = self.chats

        async def generator():
            for dialog_id, name, _msgs in chats:
                entity = SimpleNamespace(id=dialog_id)
                yield SimpleNamespace(id=dialog_id, name=name, entity=entity, message=None)

        return generator()

    def iter_messages(self, peer, limit=None):
        chat_id = getattr(peer, "id", peer)
        for dialog_id, _name, msgs in self.chats:
            if dialog_id == chat_id:
                snapshot = list(msgs)[: limit or len(msgs)]

                async def generator(items=snapshot):
                    for item in items:
                        yield item

                return generator()
        return super().iter_messages(peer, limit)


async def test_find_code_finds_the_code_in_the_service_chat(scan_env):
    client = HuntClient([message("Login code: 557815", minutes_ago=2, message_id=900)])
    use_client(scan_env, client)

    hunt = await func.find_code(telethon_session(), "557815")

    assert hunt.found is True
    assert hunt.in_service_chat is True
    assert hunt.message_id == 900


async def test_find_code_finds_a_code_in_another_chat(scan_env):
    client = HuntClient(
        [message("Login code: 111111", minutes_ago=30, message_id=800)],
        chats=[(-100777, "Some Channel", [message("code 557815 here", minutes_ago=1, message_id=12)])],
    )
    use_client(scan_env, client)

    hunt = await func.find_code(telethon_session(), "557815")

    assert hunt.found is True
    assert hunt.in_service_chat is False
    assert hunt.chat_name == "Some Channel"


async def test_find_code_says_when_the_code_is_nowhere(scan_env):
    client = HuntClient(
        [message("Login code: 111111", minutes_ago=30, message_id=800)],
        chats=[(-100777, "Some Channel", [message("hello", minutes_ago=1, message_id=12)])],
    )
    use_client(scan_env, client)

    hunt = await func.find_code(telethon_session(), "557815")

    assert hunt.found is False
    assert hunt.checked_chats >= 1


async def test_pressing_d_offers_to_verify_the_code_the_user_saw(scan_env, monkeypatch):
    client = HuntClient([message("Login code: 111111", minutes_ago=300, message_id=800)])
    use_client(scan_env, client)
    conv = FakeConv()
    conv.answer_text = "557815"
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    assert any("Jo code aapko dikha" in text for text in conv.sent)
    assert any("kahin nahi hai" in text for text in conv.sent)


async def test_verify_step_confirms_a_code_that_really_is_in_the_chat(scan_env, monkeypatch):
    client = HuntClient([message("Login code: 557815", minutes_ago=300, message_id=901)])
    use_client(scan_env, client)
    conv = FakeConv()
    conv.answer_text = "Login code: 557815. Do not give this code to anyone..."
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    assert any("isi session" in text and "557815" in text for text in conv.sent)


async def test_code_from_message_reads_a_plain_login_code():
    item = func.code_from_message(message(REAL_MESSAGE, minutes_ago=0, message_id=1))

    assert item is not None
    assert item[0] == "513425"
    assert "Do not give this code" in item[2]


async def test_code_from_message_reads_a_spoiler_wrapped_code():
    spoiler = message("Login code: 557815", minutes_ago=0, message_id=2)
    spoiler.entities = [SimpleNamespace(offset=0, length=11, _="MessageEntitySpoiler")]

    item = func.code_from_message(spoiler)

    assert item is not None
    assert item[0] == "557815"


async def test_watcher_caches_the_newest_code_and_can_be_stopped(scan_env, monkeypatch):
    client = ServiceClient([fresh_message(REAL_MESSAGE, minutes_ago=0, message_id=900)])
    use_client(scan_env, client)
    monkeypatch.setattr(func, "WATCH_SECONDS", 1)

    func.start_watcher(telethon_session())
    assert func.watcher_running(telethon_session()) is True

    for _ in range(20):
        await asyncio.sleep(0.01)
        if func.cached_code(telethon_session()):
            break

    cached = func.cached_code(telethon_session())
    assert cached is not None
    assert cached[0] == "513425"

    func.stop_watcher(telethon_session())
    await asyncio.sleep(0)
    assert func.watcher_running(telethon_session()) is False


async def test_a_code_captured_by_the_watcher_is_answered_even_when_the_chat_is_empty(
    scan_env, monkeypatch
):
    func.remember_code(telethon_session(), "557815", datetime.now(timezone.utc), REAL_MESSAGE)
    client = ServiceClient([message("Login code: 111111", minutes_ago=90, message_id=800)])
    use_client(scan_env, client)
    conv = FakeConv()
    plugin = _press_d(monkeypatch, conv)

    await plugin.otp_finder(FakeEvent())

    text = conv.first.text
    assert "557815" in text
    assert "message ab delete ho chuka hai" in text


async def test_a_code_that_lands_is_pushed_to_the_notifier(scan_env):
    seen = []

    async def notify(code, date, body):
        seen.append((code, body))

    fresh = message(REAL_MESSAGE, minutes_ago=0, message_id=910)
    fresh.date = datetime.now(timezone.utc)
    item = await func._handle_new_code(telethon_session(), fresh, notify)

    assert item == "513425"
    assert seen and seen[0][0] == "513425"
    assert func.cached_code(telethon_session())[0] == "513425"


async def test_a_non_code_message_never_reaches_the_notifier(scan_env):
    seen = []

    async def notify(code, date, body):
        seen.append(code)

    item = await func._handle_new_code(
        telethon_session(), message("@somebody joined", minutes_ago=0, message_id=911), notify
    )

    assert item is None
    assert seen == []


async def test_pressing_d_again_extends_the_watch_window(scan_env, monkeypatch):
    client = ServiceClient([fresh_message(REAL_MESSAGE, minutes_ago=0, message_id=900)])
    use_client(scan_env, client)
    monkeypatch.setattr(func, "WATCH_SECONDS", 600)
    sid = telethon_session()

    func.start_watcher(sid)
    first = func._WATCH_DEADLINE[func._cache_key(sid)]
    func.start_watcher(sid)
    second = func._WATCH_DEADLINE[func._cache_key(sid)]

    assert second >= first
    assert func.watcher_running(sid) is True
    func.stop_watcher(sid)


def test_a_dead_auth_key_gets_a_relogin_hint():
    class AuthKeyNotFound(Exception):
        pass

    hint = func.session_error_hint(AuthKeyNotFound("nope"))

    assert hint is not None
    assert "log in again" in hint


async def test_deep_scan_finds_a_code_older_than_the_recent_window(scan_env):
    old = message("Login code: 557815", minutes_ago=60 * 24 * 30, message_id=100)
    filler = [message("hello", minutes_ago=60 * 24 * day, message_id=200 + day) for day in range(1, 20)]
    client = HuntClient([message("Login code: 111111", minutes_ago=5, message_id=900), *filler, old])
    use_client(scan_env, client)

    deep = await func.deep_code_search(telethon_session(), "557815")

    assert deep.found is True
    assert deep.hits[0].message_id == 100
    assert deep.service_scanned >= 20


async def test_deep_scan_reports_counts_when_the_code_is_nowhere(scan_env):
    client = HuntClient(
        [message("Login code: 111111", minutes_ago=5, message_id=900)],
        chats=[(-100777, "Some Channel", [message("nothing", minutes_ago=1, message_id=12)])],
    )
    use_client(scan_env, client)

    deep = await func.deep_code_search(telethon_session(), "557815")

    assert deep.found is False
    assert deep.service_scanned == 1
    assert deep.dialogs_scanned == 1
    assert deep.chat_scanned == 1


class FakeTelegramClient:
    """Counts constructions so the single-connection rule can be asserted."""

    instances = 0

    def __init__(self, *_args, **_kwargs):
        FakeTelegramClient.instances += 1
        self.connected = False

    async def connect(self):
        self.connected = True

    def is_connected(self):
        return self.connected

    async def disconnect(self):
        self.connected = False


async def test_one_connection_is_reused_while_a_watcher_is_alive(scan_env, monkeypatch):
    FakeTelegramClient.instances = 0
    monkeypatch.setattr(func, "TelegramClient", FakeTelegramClient)
    monkeypatch.setattr(func, "watcher_running", lambda _session: True)
    sid = telethon_session()

    async with func.user_client(sid) as first:
        pass
    async with func.user_client(sid) as second:
        pass

    assert first is second
    assert FakeTelegramClient.instances == 1


async def test_concurrent_scans_share_the_same_client(scan_env, monkeypatch):
    FakeTelegramClient.instances = 0
    monkeypatch.setattr(func, "TelegramClient", FakeTelegramClient)
    monkeypatch.setattr(func, "watcher_running", lambda _session: True)
    sid = telethon_session()
    seen = []

    async def grab():
        async with func.user_client(sid) as client:
            seen.append(client)

    await asyncio.gather(grab(), grab(), grab())

    assert len({id(client) for client in seen}) == 1
    assert FakeTelegramClient.instances == 1


async def test_the_client_is_closed_once_nothing_is_watching(scan_env, monkeypatch):
    FakeTelegramClient.instances = 0
    monkeypatch.setattr(func, "TelegramClient", FakeTelegramClient)
    monkeypatch.setattr(func, "watcher_running", lambda _session: False)
    sid = telethon_session()

    async with func.user_client(sid) as first:
        pass
    async with func.user_client(sid) as second:
        pass

    assert first is not second
    assert FakeTelegramClient.instances == 2
    assert first.connected is False


async def test_a_code_that_was_already_there_is_not_fresh(scan_env):
    client = ServiceClient([message("Login code: 132025", minutes_ago=30, message_id=5)])
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session(), wait_seconds=0)

    assert scan.found is True
    assert scan.fresh is False


async def test_a_just_requested_code_is_fresh(scan_env):
    client = ServiceClient([fresh_message("Login code: 386474", message_id=900)])
    use_client(scan_env, client)

    scan = await func.recent_otp_codes(telethon_session(), wait_seconds=0)

    assert scan.codes[0][0] == "386474"
    assert scan.fresh is True
