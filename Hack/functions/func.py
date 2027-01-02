"""Actions performed with a *user* session.

Every function opens its own short-lived Telethon client built from the
(string) session the user supplied, does the work and disconnects again.
Long loops report progress through an optional async callback and always
survive flood-waits and per-chat failures.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from time import monotonic
from typing import Any

from telethon import TelegramClient, errors, events, functions
from telethon.sessions import StringSession
from telethon.tl.functions.account import DeleteAccountRequest, GetPasswordRequest
from telethon.tl.functions.auth import ResetAuthorizationsRequest
from telethon.tl.functions.channels import (
    DeleteChannelRequest,
    EditAdminRequest,
    GetAdminedPublicChannelsRequest,
    InviteToChannelRequest,
    JoinChannelRequest,
    LeaveChannelRequest,
)
from telethon.tl.functions.messages import DeleteChatUserRequest, ImportChatInviteRequest
from telethon.tl.types import ChannelParticipantsAdmins, ChatAdminRights, InputPeerChat

import env
from Hack.core import sessions
from Hack.core.session_utils import (
    SessionFormatError,
    inspect_session,
    mask,
    to_pyrogram,
    to_telethon,
)
from Hack.core.utils import (
    Target,
    entity_texts,
    esc,
    extract_otp,
    flood_wait_seconds,
    mask_digits,
    minutes_since,
    normalize_digits,
    paginate,
    parse_target,
    strict_otp,
)
from logger import LOGGER

LOG = LOGGER(__name__)

TELEGRAM_SERVICE_ID = 777000
INVITE_BATCH = 10
# How often and how deep to re-read the service chat while waiting for a code.
POLL_SECONDS = 2.0
POLL_MESSAGES = 10

Notifier = Callable[[str], Awaitable[None]] | None


# ---------------------------------------------------------------------------
# Session plumbing
# ---------------------------------------------------------------------------
class SessionUnauthorized(Exception):
    """The session exists but Telegram no longer accepts it."""


@dataclass(frozen=True)
class SessionHealth:
    ok: bool
    reason: str = ""
    me: Any = field(default=None, repr=False)
    dc_id: int | None = None


# One connection per session, always. Telegram revokes an auth key the moment the
# same session string is used from two places at once (AuthKeyDuplicated /
# AuthKeyUnregistered), so a scan must never open a second client while the
# watcher holds one.
_SESSION_CLIENTS: dict[str, Any] = {}
_SESSION_LOCKS: dict[str, asyncio.Lock] = {}


def _session_lock(key: str) -> asyncio.Lock:
    lock = _SESSION_LOCKS.get(key)
    if lock is None:
        lock = _SESSION_LOCKS[key] = asyncio.Lock()
    return lock


@asynccontextmanager
async def user_client(strses: str):
    """Yield the single shared Telethon client for this session string."""
    key = _cache_key(strses)
    async with _session_lock(key):
        client = _SESSION_CLIENTS.get(key)
        created = False
        if client is None or not client.is_connected():
            client = TelegramClient(
                StringSession(to_telethon(strses)),
                env.API_ID or 1,
                env.API_HASH or "0" * 32,
                connection_retries=3,
                request_retries=3,
                retry_delay=1,
                timeout=20,
                device_model="Apex String Control",
                system_version="2.0",
                app_version="2.0",
            )
            await client.connect()
            _SESSION_CLIENTS[key] = client
            created = True

    try:
        yield client
    finally:
        # stay connected only while a watcher needs it
        if created and not watcher_running(strses):
            _SESSION_CLIENTS.pop(key, None)
            with suppress(Exception):
                await client.disconnect()


def session_error_hint(exc: BaseException) -> str | None:
    """Human hint for the failures that actually break a session scan."""
    name = type(exc).__name__
    if name == "ApiIdInvalidError" or "API_ID_INVALID" in str(exc).upper():
        return (
            "API_ID/API_HASH galat hai: .env me wahi API_ID aur API_HASH daalo jo us app ke "
            "hain jisse ye session bana (my.telegram.org -> API development tools)"
        )
    hint = _auth_failure(exc)
    if hint:
        return hint
    if name == "FloodWaitError":
        return f"Telegram ne flood-wait diya hai - {getattr(exc, 'seconds', '?')} second baad try karo"
    if "peer" in str(exc).lower():
        return "Telegram service chat (777000) resolve nahi hua - app me 'Telegram' chat ek baar kholo"
    return None


def _auth_failure(exc: BaseException) -> str | None:
    name = type(exc).__name__
    if name in {"AuthKeyDuplicatedError", "AuthKeyUnregisteredError", "AuthKeyNotFound"}:
        return (
            "this session string is no longer usable (auth key unregistered) - log in again "
            "and send a fresh session string. Never call sendCode with a session you want to keep"
        )
    if name in {"SessionRevokedError", "SessionExpiredError"}:
        return "this session was logged out or revoked"
    if name in {"UserDeactivatedBanError", "UserDeactivatedError"}:
        return "this account is deactivated or banned"
    if "AUTH_KEY" in str(exc).upper() or "UNAUTHORIZED" in str(exc).upper():
        return f"Telegram rejected the session ({type(exc).__name__})"
    return None


async def _auto_join(client) -> list[str]:
    from Hack.plugins import force_sub

    joined: list[str] = []
    for kind, ident, _url in await force_sub.channels():
        if kind != "username":
            continue
        try:
            await client(JoinChannelRequest(ident))
            joined.append(ident)
        except errors.UserAlreadyParticipantError:
            continue
        except Exception as exc:
            LOG.debug("auto-join %s failed: %s", ident, exc)
    return joined


async def prepare_session(strses: str, *, auto_join: bool = True) -> tuple[SessionHealth, list[str]]:
    """Validate a string and optionally make the account join required chats."""
    try:
        session_string = to_telethon(strses)
    except SessionFormatError as exc:
        return SessionHealth(False, str(exc)), []

    joined: list[str] = []
    try:
        async with user_client(session_string) as client:
            if not await client.is_user_authorized():
                return SessionHealth(False, "this session is logged out or revoked"), []
            me = await client.get_me()
            if me is None:
                return SessionHealth(False, "Telegram returned no account for this session"), []
            if getattr(me, "bot", False):
                return SessionHealth(False, "that is a bot session - send a user session"), []
            if auto_join:
                joined = await _auto_join(client)
            return SessionHealth(True, "ok", me, getattr(client.session, "dc_id", None)), joined
    except (OSError, asyncio.TimeoutError) as exc:
        return SessionHealth(False, f"could not reach Telegram: {exc}"), joined
    except Exception as exc:
        reason = session_error_hint(exc) or _auth_failure(exc)
        if reason:
            return SessionHealth(False, reason), joined
        LOG.warning("session probe failed: %s", exc)
        return SessionHealth(False, f"{type(exc).__name__}: {exc}"), joined


async def ask_session(conv, *, force: bool = False) -> str | None:
    """Return a validated session string, asking the user once and caching it."""
    user_id = conv.chat_id
    if not force:
        cached = sessions.get(user_id)
        if cached:
            return cached

    prompt = await conv.send_message(
        "🔑 <b>Send your session string</b>\n\n"
        "Telethon (<code>1…</code>) or Pyrogram (base64url) both work.\n"
        "<i>It is kept in memory only and expires automatically.</i>",
        parse_mode="html",
    )
    try:
        message = await conv.get_response(timeout=180)
    except asyncio.TimeoutError:
        with suppress(Exception):
            await prompt.delete()
        await conv.send_message("⌛ Timed out. Tap the button again when ready.")
        return None

    raw = (message.text or "").strip()
    for sent in (prompt, message):
        with suppress(Exception):
            await sent.delete()

    if not raw:
        await conv.send_message("❌ That message had no text. Send the session string itself.")
        return None
    if raw.startswith("/"):
        await conv.send_message("❌ Cancelled.")
        return None
    try:
        info = inspect_session(raw)
    except SessionFormatError as exc:
        await conv.send_message(f"❌ <b>Invalid session</b>\n<code>{esc(exc)}</code>", parse_mode="html")
        return None

    health, joined = await prepare_session(raw)
    if not health.ok:
        await conv.send_message(f"❌ <b>Cannot use this session</b>\n<code>{esc(health.reason)}</code>", parse_mode="html")
        return None

    sessions.set(user_id, to_telethon(raw))
    if AUTO_WATCH:
        _start_watcher(raw)
    note = f"🔑 <b>Session accepted</b>\n<code>{mask(raw)}</code>\n{info.fmt} · DC {info.dc_id}"
    if joined:
        note += f"\n✅ Joined: {esc(', '.join(joined))}"
    note += "\n\n<i>Cached for this chat until it expires or /session clear.</i>"
    await conv.send_message(note, parse_mode="html")
    return raw


def forget_session(user_id: int) -> None:
    cached = sessions.get(user_id)
    if cached:
        stop_watcher(cached)
    sessions.clear(user_id)


# ---------------------------------------------------------------------------
# Account information
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Account:
    user_id: int
    first_name: str = ""
    last_name: str = ""
    username: str = ""
    phone: str = ""
    dc_id: int | None = None
    premium: bool = False

    @property
    def full_name(self) -> str:
        return " ".join(part for part in (self.first_name, self.last_name) if part) or "—"

    def render(self) -> str:
        phone = f"+{self.phone}" if self.phone else "hidden"
        username = f"@{self.username}" if self.username else "none"
        return (
            "<b>👤 Account</b>\n"
            f"<b>ID:</b> <code>{self.user_id}</code>\n"
            f"<b>Name:</b> {esc(self.full_name)}\n"
            f"<b>Username:</b> {esc(username)}\n"
            f"<b>Phone:</b> <code>{esc(phone)}</code>\n"
            f"<b>Datacenter:</b> {self.dc_id if self.dc_id is not None else 'unknown'}\n"
            f"<b>Premium:</b> {'yes' if self.premium else 'no'}"
        )


def account_from_user(user: Any, dc_id: int | None = None) -> Account:
    return Account(
        user_id=int(getattr(user, "id", 0) or 0),
        first_name=getattr(user, "first_name", None) or "",
        last_name=getattr(user, "last_name", None) or "",
        username=getattr(user, "username", None) or "",
        phone=getattr(user, "phone", None) or "",
        dc_id=dc_id,
        premium=bool(getattr(user, "premium", False)),
    )


async def fetch_account(strses: str) -> Account:
    async with user_client(strses) as client:
        me = await client.get_me()
        if me is None:
            raise SessionUnauthorized("Telegram returned no account for this session")
        phone = getattr(me, "phone", None)
        if not phone:
            try:
                full = await client(functions.users.GetFullUserRequest("me"))
                users = getattr(full, "users", None) or []
                phone = getattr(users[0], "phone", None) if users else None
            except Exception as exc:
                LOG.debug("full user lookup failed: %s", exc)
        account = account_from_user(me, getattr(client.session, "dc_id", None))
        if phone and not account.phone:
            account = Account(
                account.user_id,
                account.first_name,
                account.last_name,
                account.username,
                phone,
                account.dc_id,
                account.premium,
            )
        return account


async def list_owned_channels(strses: str) -> list[str]:
    """Public channels/groups the account owns (via GetAdminedPublicChannels)."""
    async with user_client(strses) as client:
        result = await client(GetAdminedPublicChannelsRequest(by_location=False, check_limit=False))
        names: list[str] = []
        for chat in getattr(result, "chats", []) or []:
            title = getattr(chat, "title", None) or "untitled"
            username = getattr(chat, "username", None)
            names.append(f"{title} — @{username}" if username else title)
        return names


# ---------------------------------------------------------------------------
# Chat management
# ---------------------------------------------------------------------------
@dataclass
class ActionResult:
    ok: bool
    summary: str
    counters: dict[str, int] = field(default_factory=dict)


async def _peer(client, target: Target):
    if target.kind in {"username", "id"}:
        return await client.get_input_entity(target.value)
    raise ValueError("invite links cannot be used here")


async def _leave(client, entity) -> None:
    """Leave a channel/supergroup or a basic group, whichever this peer is."""
    peer = await client.get_input_entity(entity)
    if isinstance(peer, InputPeerChat):
        me = await client.get_input_entity("me")
        await client(DeleteChatUserRequest(peer.chat_id, me))
        return
    await client(LeaveChannelRequest(peer))


async def join_chat(strses: str, raw_target: str) -> ActionResult:
    target = parse_target(raw_target)
    async with user_client(strses) as client:
        if target.kind == "invite":
            await client(ImportChatInviteRequest(target.value))
        else:
            await client(JoinChannelRequest(await _peer(client, target)))
    return ActionResult(True, "✅ Joined the chat.")


async def leave_chat(strses: str, raw_target: str) -> ActionResult:
    target = parse_target(raw_target)
    async with user_client(strses) as client:
        await _leave(client, await _peer(client, target))
    return ActionResult(True, "✅ Left the chat.")


async def delete_chat(strses: str, raw_target: str) -> ActionResult:
    target = parse_target(raw_target)
    async with user_client(strses) as client:
        peer = await _peer(client, target)
        try:
            await client(DeleteChannelRequest(peer))
        except Exception as exc:
            if type(exc).__name__ not in {"ChannelInvalidError", "ChatIdInvalidError"}:
                raise
            await client(functions.messages.DeleteChatRequest(getattr(peer, "chat_id", 0)))
    return ActionResult(True, "🗑 Chat deleted.")


async def ban_all(strses: str, raw_target: str, notify: Notifier = None) -> ActionResult:
    """Remove (ban) every non-admin member of a group."""
    target = parse_target(raw_target)
    delay = env.CONFIG.action_delay
    banned = skipped = failed = processed = 0
    async with user_client(strses) as client:
        peer = await _peer(client, target)
        me = await client.get_me()
        admins = {
            user.id
            async for user in client.iter_participants(
                peer, filter=ChannelParticipantsAdmins, aggressive=True
            )
        }
        async for user in client.iter_participants(peer, aggressive=True):
            processed += 1
            if user.id == me.id or user.id in admins:
                skipped += 1
                continue
            try:
                await client.edit_permissions(peer, user.id, view_messages=False)
                banned += 1
            except Exception as exc:
                wait = flood_wait_seconds(exc)
                if wait is not None and wait <= 180:
                    await asyncio.sleep(wait + 1)
                    try:
                        await client.edit_permissions(peer, user.id, view_messages=False)
                        banned += 1
                        continue
                    except Exception:
                        pass
                failed += 1
            if notify and processed % 25 == 0:
                await notify(f"🚫 Banning… {banned} removed · {failed} failed · {skipped} skipped")
            if delay:
                await asyncio.sleep(delay)
    return ActionResult(
        True,
        f"🚫 <b>Ban complete</b>\nRemoved: <code>{banned}</code>\n"
        f"Skipped (admins/you): <code>{skipped}</code>\nFailed: <code>{failed}</code>",
        {"banned": banned, "skipped": skipped, "failed": failed},
    )


async def _dialogs(client, *, groups: bool, channels: bool, users: bool) -> list[Any]:
    exclude = {env.LOG_GROUP_ID, env.CONFIG.log_group_id} - {0}
    seen: dict[int, None] = {}
    result: list[Any] = []
    async for dialog in client.iter_dialogs():
        if dialog.id in exclude or dialog.id in seen:
            continue
        wanted = (
            (groups and dialog.is_group)
            or (channels and dialog.is_channel and not dialog.is_group)
            or (users and dialog.is_user)
        )
        if wanted:
            seen[dialog.id] = None
            result.append(dialog)
    return result


async def dialog_ids(
    strses: str, *, groups: bool = False, channels: bool = False, users: bool = False
) -> list[int]:
    async with user_client(strses) as client:
        return [dialog.id for dialog in await _dialogs(client, groups=groups, channels=channels, users=users)]


async def leave_all(strses: str, notify: Notifier = None) -> ActionResult:
    delay = env.CONFIG.action_delay
    left = failed = 0
    async with user_client(strses) as client:
        dialogs = await _dialogs(client, groups=True, channels=True, users=False)
        total = len(dialogs)
        for index, dialog in enumerate(dialogs, start=1):
            try:
                await _leave(client, dialog.entity)
                left += 1
            except Exception as exc:
                wait = flood_wait_seconds(exc)
                if wait is not None and wait <= 180:
                    await asyncio.sleep(wait + 1)
                    with suppress(Exception):
                        await _leave(client, dialog.entity)
                        left += 1
                        continue
                failed += 1
            if notify and (index % 10 == 0 or index == total):
                await notify(f"🚪 Leaving… {left}/{total} done · {failed} failed")
            if delay:
                await asyncio.sleep(delay)
    return ActionResult(
        True,
        f"🚪 <b>Leave all complete</b>\nLeft: <code>{left}</code>\nFailed: <code>{failed}</code>",
        {"left": left, "failed": failed},
    )


async def broadcast_many(strses: str, ids: Sequence[int], text: str, notify: Notifier = None) -> ActionResult:
    """Message every id over a single connection, surviving flood-waits."""
    delay = env.CONFIG.broadcast_delay
    sent = failed = 0
    async with user_client(strses) as client:
        for index, chat_id in enumerate(ids, start=1):
            try:
                await client.send_message(chat_id, text, link_preview=False)
                sent += 1
            except Exception as exc:
                wait = flood_wait_seconds(exc)
                if wait is not None and wait <= 180:
                    await asyncio.sleep(wait + 1)
                    with suppress(Exception):
                        await client.send_message(chat_id, text, link_preview=False)
                        sent += 1
                        continue
                failed += 1
            if notify and index % 10 == 0:
                await notify(f"📨 Broadcasting… {sent} sent · {failed} failed · {index}/{len(ids)}")
            if delay:
                await asyncio.sleep(delay)
    return ActionResult(
        True,
        f"📨 <b>Broadcast finished</b>\nSent: <code>{sent}</code>\nFailed: <code>{failed}</code>",
        {"sent": sent, "failed": failed},
    )


async def scrape_and_invite(
    strses: str,
    source: str,
    destination: str,
    limit: int | None = None,
    notify: Notifier = None,
) -> ActionResult:
    """Copy members of one chat into another in small batches."""
    src_target = parse_target(source)
    dst_target = parse_target(destination)
    cap = limit or env.CONFIG.invite_limit
    added = failed = 0
    async with user_client(strses) as client:
        src = await _peer(client, src_target)
        dst = await _peer(client, dst_target)
        members: list[int] = []
        async for user in client.iter_participants(src, aggressive=True):
            if getattr(user, "bot", False) or getattr(user, "deleted", False):
                continue
            members.append(user.id)
        members = members[:cap]
        if notify:
            await notify(f"🧲 Scraped <code>{len(members)}</code> members, inviting…")
        for batch in paginate(members, INVITE_BATCH):
            try:
                await client(InviteToChannelRequest(dst, list(batch)))
                added += len(batch)
            except Exception as exc:
                wait = flood_wait_seconds(exc)
                if wait is not None:
                    await asyncio.sleep(min(wait, 180) + 1)
                for user_id in batch:
                    try:
                        await client(InviteToChannelRequest(dst, [user_id]))
                        added += 1
                    except Exception:
                        failed += 1
                    await asyncio.sleep(env.CONFIG.action_delay)
            if notify:
                await notify(f"🧲 Inviting… {added} added · {failed} failed")
            await asyncio.sleep(env.CONFIG.action_delay)
    return ActionResult(
        True,
        f"🧲 <b>Invite complete</b>\nAdded: <code>{added}</code>\nFailed: <code>{failed}</code>",
        {"added": added, "failed": failed},
    )


async def set_admin(strses: str, chat: str, user: str, *, promote: bool) -> ActionResult:
    chat_target = parse_target(chat)
    user_target = parse_target(user)
    async with user_client(strses) as client:
        peer = await _peer(client, chat_target)
        member = await _peer(client, user_target)
        if promote:
            rights = ChatAdminRights(
                change_info=True,
                delete_messages=True,
                ban_users=True,
                invite_users=True,
                pin_messages=True,
                manage_call=True,
            )
            await client(EditAdminRequest(peer, member, rights, "Apex"))
            return ActionResult(True, "⬆️ User promoted to admin.")
        await client(EditAdminRequest(peer, member, ChatAdminRights(), ""))
        return ActionResult(True, "⬇️ Admin rights removed.")


# ---------------------------------------------------------------------------
# Account level actions
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class OtpScan:
    """Result of looking for login codes in the Telegram service chat."""

    codes: list[tuple[str, Any, str]] = field(default_factory=list)
    scanned: int = 0
    peer_found: bool = True
    note: str = ""
    account: str = ""
    samples: list[str] = field(default_factory=list)
    digit_messages: int = 0
    peer_id: int | None = None
    service_messages: int = 0
    first_message_id: int | None = None
    seen_ids: set[int] = field(default_factory=set)
    seen_codes: set[str] = field(default_factory=set)
    # True when the newest code is younger than fresh_seconds or arrived after the
    # first read: that is the code the user is requesting right now. A code that
    # was already there before the wait belongs to an earlier login attempt.
    fresh: bool = False
    # Messages newer than the newest code that no longer exist: Telegram deletes a
    # login-code message once it is used, so a gap means "a code arrived and is gone".
    deleted_after_code: int = 0
    newest_code_id: int | None = None
    # A code this bot saw earlier for the same session whose message Telegram has
    # since deleted. Survives the delete, so a login is never lost to it.
    cached: tuple[str, Any, str] | None = None
    # Newest message of the chat, verbatim, so the reply can always show it.
    latest_id: int | None = None
    latest_date: Any = None
    latest_body: str = ""

    @property
    def found(self) -> bool:
        return bool(self.codes)


# Codes the bot has already seen, keyed by a hash of the session string. Telegram
# deletes a login-code message once it is used, so remembering the text is the
# only way to answer after that.
_CODE_CACHE: dict[str, tuple[str, Any, str]] = {}
CODE_CACHE_SECONDS = 900


def _cache_key(strses: str) -> str:
    return hashlib.sha256(strses.encode()).hexdigest()[:32]


def remember_code(strses: str, code: str, date: Any, body: str) -> None:
    """Keep the newest code seen for this session, for when the message vanishes."""
    if not code:
        return
    key = _cache_key(strses)
    previous = _CODE_CACHE.get(key)
    if previous is not None and _timestamp(previous[1]) > _timestamp(date):
        return
    _CODE_CACHE[key] = (code, date, body)


def cached_code(strses: str, *, ttl: float | None = None) -> tuple[str, Any, str] | None:
    """Return the remembered code when it is still young enough to be useful."""
    ttl = CODE_CACHE_SECONDS if ttl is None else ttl
    entry = _CODE_CACHE.get(_cache_key(strses))
    if entry is None:
        return None
    age = time.time() - _timestamp(entry[1])
    return entry if 0 <= age <= ttl else None


def forget_cached_code(strses: str) -> None:
    _CODE_CACHE.pop(_cache_key(strses), None)


def code_from_message(message: Any) -> tuple[str, Any, str] | None:
    """Return (code, date, body) for a login-code message, or None."""
    body = getattr(message, "message", None) or getattr(message, "text", None) or ""
    if not body:
        return None
    code = strict_otp(body)
    if code is None:
        for part in entity_texts(body, getattr(message, "entities", None)):
            code = strict_otp(part)
            if code:
                break
    code = code or extract_otp(body)
    if not code:
        return None
    return code, getattr(message, "date", None), body


# Keeping a client connected is the only way to see a login code: Telegram deletes
# the message as soon as it is used, so a scan that runs a minute later finds
# nothing at all (the id simply disappears above the newest message).
_WATCHERS: dict[str, asyncio.Task] = {}
_WATCH_DEADLINE: dict[str, float] = {}
AUTO_WATCH = True
WATCH_SECONDS = 1800
MAX_WATCHERS = 20


def start_watcher(strses: str, notify: Any = None) -> None:
    """Public name for the background service-chat watcher.

    ``notify`` is an async callable ``(code, date, body)`` that receives every code
    the moment it lands, so the chat can be told without waiting for a button.
    """
    _start_watcher(strses, notify)


async def _seed_codes(client: Any, strses: str, limit: int = 20) -> None:
    with suppress(Exception):
        async for message in client.iter_messages(TELEGRAM_SERVICE_ID, limit=limit):
            item = code_from_message(message)
            if item:
                remember_code(strses, *item)


async def _handle_new_code(strses: str, message: Any, notify: Any = None) -> str | None:
    """Cache a code that just arrived and hand it to the notifier."""
    item = code_from_message(message)
    if item is None:
        return None
    remember_code(strses, *item)
    if notify is not None:
        with suppress(Exception):
            await notify(*item)
    return item[0]


def _start_watcher(strses: str, notify: Any = None) -> None:
    """Watch the service chat in the background and cache every code that arrives."""
    key = _cache_key(strses)
    task = _WATCHERS.get(key)
    if task is not None and not task.done():
        # another press extends the window instead of opening a second client
        _WATCH_DEADLINE[key] = monotonic() + WATCH_SECONDS
        return
    _WATCH_DEADLINE[key] = monotonic() + WATCH_SECONDS
    if len(_WATCHERS) >= MAX_WATCHERS:
        oldest = next(iter(_WATCHERS))
        _stop_watcher_key(oldest)

    stop = asyncio.Event()

    async def watch() -> None:
        try:
            async with user_client(strses) as client:
                await _seed_codes(client, strses)

                async def on_message(event: Any) -> None:
                    await _handle_new_code(strses, getattr(event, "message", None), notify)

                with suppress(Exception):
                    client.add_event_handler(on_message, events.NewMessage(chats=[TELEGRAM_SERVICE_ID]))
                _WATCH_DEADLINE[key] = monotonic() + WATCH_SECONDS
                while not stop.is_set():
                    if monotonic() >= _WATCH_DEADLINE.get(key, 0):
                        break
                    await asyncio.sleep(2)
        except Exception as exc:  # a dead watcher must never hurt the bot
            LOG.debug("otp watcher stopped: %s", exc)
        finally:
            _WATCH_DEADLINE.pop(key, None)
            if _WATCHERS.get(key) is current:
                _WATCHERS.pop(key, None)

    current = asyncio.create_task(watch())
    _WATCHERS[key] = current


def _stop_watcher_key(key: str) -> None:
    _WATCH_DEADLINE.pop(key, None)
    task = _WATCHERS.pop(key, None)
    if task is not None:
        task.cancel()


def stop_watcher(strses: str) -> None:
    _stop_watcher_key(_cache_key(strses))


def watcher_running(strses: str) -> bool:
    task = _WATCHERS.get(_cache_key(strses))
    return task is not None and not task.done()


def _account_label(me: Any) -> str:
    if me is None:
        return "unknown account"
    name = " ".join(
        part for part in (getattr(me, "first_name", None), getattr(me, "last_name", None)) if part
    )
    parts = [name or "—"]
    if getattr(me, "username", None):
        parts.append(f"@{me.username}")
    if getattr(me, "phone", None):
        parts.append(f"+{me.phone}")
    if getattr(me, "id", None):
        parts.append(f"id {me.id}")
    return " · ".join(parts)


async def _service_peer(client):
    """Locate the Telegram service account (id 777000) for this account.

    The username ``@Telegram`` belongs to the official news **channel**, not to
    the service account that delivers login codes, so a username lookup is only
    accepted when it really resolves to id 777000. Dialogs first: their entity
    already carries the access hash.
    """
    # The archived folder is a separate dialog list on Telegram's side, so a
    # user who archived the "Telegram" chat would never be found by the default
    # call. Search the main list and the archive explicitly.
    for folder in (None, 0, 1):
        with suppress(Exception):
            async for dialog in client.iter_dialogs(limit=500, folder=folder):
                if getattr(dialog, "id", None) == TELEGRAM_SERVICE_ID:
                    return dialog.entity, TELEGRAM_SERVICE_ID

    with suppress(Exception):
        peer = await client.get_entity(TELEGRAM_SERVICE_ID)
        if getattr(peer, "id", None) == TELEGRAM_SERVICE_ID:
            return peer, TELEGRAM_SERVICE_ID

    for candidate in ("Telegram", "telegram"):
        with suppress(Exception):
            peer = await client.get_entity(candidate)
            if getattr(peer, "id", None) == TELEGRAM_SERVICE_ID:
                return peer, TELEGRAM_SERVICE_ID
    return None, None


@dataclass
class _Collector:
    """Mutable accumulator behind the immutable :class:`OtpScan` result."""

    scanned: int = 0
    service_messages: int = 0
    digit_messages: int = 0
    first_message_id: int | None = None
    samples: list[str] = field(default_factory=list)
    codes: list[tuple[str, Any, str]] = field(default_factory=list)
    order: list[tuple[int, float]] = field(default_factory=list)
    # A code we can trust: keyword-anchored ("Login code: 123456") or a message
    # that is nothing but the code. Untrusted loose numbers (a session id in a
    # service notice) are dropped as soon as any trusted code exists.
    trusted: list[bool] = field(default_factory=list)
    baseline_id: int = 0
    latest_id: int | None = None
    latest_date: Any = None
    latest_body: str = ""
    max_seen_id: int = 0
    seen_message_ids: set[int] = field(default_factory=set)
    seen_codes: set[str] = field(default_factory=set)

    def newest_code_id(self) -> int | None:
        return self.order[0][0] or None if self.order else None

    def deleted_after_code(self) -> int:
        """Count ids that should sit above the newest code but no longer exist."""
        newest = self.newest_code_id()
        if newest is None or not self.max_seen_id or self.max_seen_id <= newest:
            return 0
        return self.max_seen_id - newest - 1

    def to_scan(self, account: str, peer_id: int | None, *, fresh: bool = False) -> OtpScan:
        codes = list(self.codes)
        if any(self.trusted):
            # A real "Login code: 123456" beats loose numbers found elsewhere.
            # The filter is by trust, never by age: a newer code that is simply
            # not keyword-anchored (another language, bare code) must still win.
            pairs = zip(codes, self.trusted, strict=True)
            codes = [code for code, trusted in pairs if trusted]
        return OtpScan(
            codes=codes,
            scanned=self.scanned,
            account=account,
            samples=list(self.samples),
            digit_messages=self.digit_messages,
            peer_id=peer_id,
            service_messages=self.service_messages,
            first_message_id=self.first_message_id,
            seen_ids=set(self.seen_message_ids),
            seen_codes=set(self.seen_codes),
            fresh=fresh,
            latest_id=self.latest_id,
            latest_date=self.latest_date,
            latest_body=self.latest_body,
            deleted_after_code=self.deleted_after_code(),
            newest_code_id=self.newest_code_id(),
        )


async def recent_otp_codes(
    strses: str,
    limit: int = 100,
    *,
    wait_seconds: float = 0,
    fresh_seconds: float = 120,
    settle_seconds: float = 8,
    on_wait: Callable[[float], Awaitable[None]] | None = None,
) -> OtpScan:
    """Return the login codes of the Telegram service chat, newest first.

    Ordering uses the message id, which grows monotonically inside a chat, so a
    code that arrived seconds ago always wins over an older one whose timestamp
    happens to be equal.

    Polling rules: when a code older than ``fresh_seconds`` is the newest one, the
    chat is polled until a fresh code shows up (or ``wait_seconds`` runs out).
    Even when a code exists, ``settle_seconds`` of polling always happens so a
    message that is still in flight is not missed; the wait ends immediately once
    a message newer than the first read carries a code.
    """
    async with user_client(strses) as client:
        account = ""
        with suppress(Exception):
            account = _account_label(await client.get_me())
        peer, peer_id = await _service_peer(client)
        if peer is None:
            return OtpScan(
                peer_found=False,
                account=account,
                note=(
                    "the Telegram service chat (id 777000) was not found - open the "
                    "'Telegram' chat in this account once, then try again"
                ),
            )

        collector = _Collector()
        await _collect_codes(client, peer, limit, collector)
        collector.baseline_id = collector.first_message_id or 0

        # Listen for the code while waiting instead of only polling: Telegram pushes
        # the service message the moment the user requests it, so the answer is
        # instant and a message that is edited or deleted seconds later is still
        # caught. Polling stays on as the fallback.
        incoming: asyncio.Queue = asyncio.Queue()

        async def _on_service_message(event: Any) -> None:
            message = getattr(event, "message", None)
            if message is not None and _is_service_message(message):
                incoming.put_nowait(message)

        add_handler = getattr(client, "add_event_handler", None)
        if add_handler is not None:
            with suppress(Exception):
                add_handler(_on_service_message, events.NewMessage())

        # Always give a code that is still in flight a short settle window: pressing
        # D right after requesting a code is the normal flow, and the message may
        # land a few seconds later than the first read. While the newest code is
        # still stale, keep waiting for the full window instead.
        settle_deadline = monotonic() + max(0.0, settle_seconds)
        deadline = monotonic() + max(0.0, wait_seconds)
        while True:
            if _code_arrived_after_baseline(collector):
                break
            now = monotonic()
            if now >= deadline:
                break
            if collector.codes and now >= settle_deadline and _newest_is_fresh(collector, fresh_seconds):
                break
            if on_wait is not None:
                with suppress(Exception):
                    await on_wait(round(now - (deadline - max(0.0, wait_seconds)), 1))
            pushed = await _next_message(incoming, POLL_SECONDS)
            if pushed is not None:
                _collect_message(pushed, collector)
            while not incoming.empty():
                _collect_message(incoming.get_nowait(), collector)
            await _collect_codes(client, peer, POLL_MESSAGES, collector)
        fresh = _code_arrived_after_baseline(collector) or _newest_is_fresh(collector, fresh_seconds)
        scan = collector.to_scan(account, peer_id, fresh=fresh)
        if scan.found:
            remember_code(strses, *scan.codes[0])
        remembered = cached_code(strses)
        if remembered is not None:
            newest_known = _timestamp(scan.codes[0][1]) if scan.found else 0.0
            if _timestamp(remembered[1]) > newest_known:
                scan = replace(scan, cached=remembered)
        return scan


@dataclass(frozen=True)
class DeepSearch:
    """Result of paging through history instead of trusting server search."""

    code: str
    hits: tuple[CodeHunt, ...] = ()
    service_scanned: int = 0
    dialogs_scanned: int = 0
    chat_scanned: int = 0
    search_works: bool = False

    @property
    def found(self) -> bool:
        return bool(self.hits)


async def _scan_chat_for_code(client: Any, peer: Any, code: str, limit: int) -> tuple[Any, int]:
    """Page through a chat and return (matching message, messages read)."""
    read = 0
    async for message in client.iter_messages(peer, limit=limit):
        read += 1
        body = getattr(message, "message", None) or getattr(message, "text", None) or ""
        if code in body:
            return message, read
    return None, read


async def deep_code_search(
    strses: str,
    code: str,
    *,
    service_limit: int = 20000,
    dialog_limit: int = 200,
    per_chat: int = 300,
) -> DeepSearch:
    """Find ``code`` by reading history page by page, in the service chat first.

    Server-side search is validated with a canary before it is trusted: some
    backends answer an empty list to every query, and then only a full walk finds
    anything. Nothing here can see a message that Telegram already deleted.
    """
    code = (code or "").strip()
    if not code:
        return DeepSearch(code="")

    hits: list[CodeHunt] = []
    async with user_client(strses) as client:
        peer, _peer_id = await _service_peer(client)
        service_scanned = 0
        search_works = False

        if peer is not None:
            with suppress(Exception):
                async for _message in client.iter_messages(peer, limit=1, search="Login code"):
                    search_works = True
                    break

            message, service_scanned = await _scan_chat_for_code(client, peer, code, service_limit)
            if message is not None:
                hits.append(
                    CodeHunt(
                        code=code,
                        found=True,
                        chat_id=TELEGRAM_SERVICE_ID,
                        chat_name="Telegram (777000)",
                        message_id=getattr(message, "id", None),
                        date=getattr(message, "date", None),
                        body=getattr(message, "message", None) or "",
                        checked_chats=1,
                    )
                )

        dialogs_scanned = 0
        chat_scanned = 0
        if not hits:
            async for dialog in client.iter_dialogs(limit=dialog_limit):
                dialogs_scanned += 1
                entity = getattr(dialog, "entity", None)
                if entity is None:
                    continue
                with suppress(Exception):
                    message, read = await _scan_chat_for_code(client, entity, code, per_chat)
                    chat_scanned += read
                    if message is not None:
                        hits.append(
                            CodeHunt(
                                code=code,
                                found=True,
                                chat_id=getattr(dialog, "id", None),
                                chat_name=getattr(dialog, "name", "") or "",
                                message_id=getattr(message, "id", None),
                                date=getattr(message, "date", None),
                                body=getattr(message, "message", None) or "",
                                checked_chats=dialogs_scanned,
                            )
                        )
                        return DeepSearch(
                            code=code,
                            hits=tuple(hits),
                            service_scanned=service_scanned,
                            dialogs_scanned=dialogs_scanned,
                            chat_scanned=chat_scanned,
                            search_works=search_works,
                        )

        return DeepSearch(
            code=code,
            hits=tuple(hits),
            service_scanned=service_scanned,
            dialogs_scanned=dialogs_scanned,
            chat_scanned=chat_scanned,
            search_works=search_works,
        )


@dataclass(frozen=True)
class CodeHunt:
    """Where a code the user received actually lives, if it lives here at all."""

    code: str
    found: bool = False
    chat_id: int | None = None
    chat_name: str = ""
    message_id: int | None = None
    date: Any = None
    body: str = ""
    checked_chats: int = 0

    @property
    def in_service_chat(self) -> bool:
        return self.found and self.chat_id == TELEGRAM_SERVICE_ID


async def find_code(
    strses: str,
    code: str,
    *,
    service_limit: int = 200,
    dialog_limit: int = 150,
    per_chat: int = 8,
) -> CodeHunt:
    """Look for ``code`` in the service chat, then in every other chat of the account.

    A code that is nowhere in the account cannot have been delivered to it, which
    is the only definitive answer to "the bot gave me the wrong OTP".
    """
    code = (code or "").strip()
    if not code:
        return CodeHunt(code="")

    async with user_client(strses) as client:
        peer, _peer_id = await _service_peer(client)
        if peer is not None:
            with suppress(Exception):
                async for message in client.iter_messages(peer, limit=5, search=code):
                    body = getattr(message, "message", None) or getattr(message, "text", None) or ""
                    if code in body:
                        return CodeHunt(
                            code=code,
                            found=True,
                            chat_id=TELEGRAM_SERVICE_ID,
                            chat_name="Telegram (777000)",
                            message_id=getattr(message, "id", None),
                            date=getattr(message, "date", None),
                            body=body,
                            checked_chats=1,
                        )
            async for message in client.iter_messages(peer, limit=service_limit):
                body = getattr(message, "message", None) or getattr(message, "text", None) or ""
                if code in body:
                    return CodeHunt(
                        code=code,
                        found=True,
                        chat_id=TELEGRAM_SERVICE_ID,
                        chat_name="Telegram (777000)",
                        message_id=getattr(message, "id", None),
                        date=getattr(message, "date", None),
                        body=body,
                        checked_chats=1,
                    )

        checked = 0
        async for dialog in client.iter_dialogs(limit=dialog_limit):
            checked += 1
            entity = getattr(dialog, "entity", None)
            if entity is None:
                continue
            with suppress(Exception):
                async for message in client.iter_messages(entity, limit=per_chat):
                    body = getattr(message, "message", None) or getattr(message, "text", None) or ""
                    if code in body:
                        return CodeHunt(
                            code=code,
                            found=True,
                            chat_id=getattr(dialog, "id", None),
                            chat_name=getattr(dialog, "name", "") or str(getattr(dialog, "id", "")),
                            message_id=getattr(message, "id", None),
                            date=getattr(message, "date", None),
                            body=body,
                            checked_chats=checked,
                        )
        return CodeHunt(code=code, checked_chats=checked)


async def _collect_codes(client: Any, peer: Any, limit: int, collector: _Collector) -> None:
    """Merge the newest ``limit`` messages of ``peer`` into ``collector``."""
    async for message in client.iter_messages(peer, limit=limit):
        _collect_message(message, collector)


def _collect_message(message: Any, collector: _Collector) -> None:
    """Merge one service-chat message into ``collector``."""
    message_id = getattr(message, "id", None)
    if isinstance(message_id, int):
        if message_id in collector.seen_message_ids:
            return
        collector.seen_message_ids.add(message_id)
    collector.scanned += 1
    if isinstance(message_id, int) and message_id > collector.max_seen_id:
        collector.max_seen_id = message_id
    if collector.first_message_id is None:
        collector.first_message_id = message_id

    body = getattr(message, "message", None) or getattr(message, "text", None) or ""
    if body and (collector.latest_id is None or _message_rank(message_id) >= _message_rank(collector.latest_id)):
        if isinstance(message_id, int):
            collector.latest_id = message_id
        collector.latest_date = getattr(message, "date", None)
        collector.latest_body = body
    if _is_service_message(message) or collector.scanned == 1:
        collector.service_messages += 1
        if body:
            if any(char.isdigit() for char in body):
                collector.digit_messages += 1
            if len(collector.samples) < 4:
                collector.samples.append(mask_digits(body))

    strict = strict_otp(body)
    if strict is None:
        # Telegram can wrap the code in a spoiler entity; try its slice.
        for part in entity_texts(body, getattr(message, "entities", None)):
            strict = strict_otp(part)
            if strict:
                break
    code = strict or extract_otp(body)
    if not code or code in collector.seen_codes:
        return
    collector.seen_codes.add(code)
    date = getattr(message, "date", None)
    collector.codes.append((code, date, body))
    collector.order.append((_message_rank(message_id), _timestamp(date)))
    collector.trusted.append(bool(strict) or _is_bare_code(body, code))
    _sort_codes(collector)


async def _next_message(incoming: asyncio.Queue, timeout: float) -> Any | None:
    """Wait for a pushed service message, or for ``timeout`` seconds."""
    with suppress(asyncio.TimeoutError):
        return await asyncio.wait_for(incoming.get(), timeout=max(0.0, timeout))
    return None


def _is_bare_code(body: object, code: str) -> bool:
    """True when the message is nothing but the code ("513425", "5 1 3 4 2 5")."""
    cleaned = normalize_digits(body).strip()
    return bool(cleaned) and len(cleaned) <= 12 and "".join(c for c in cleaned if c.isdigit()) == code


def _sort_codes(collector: _Collector) -> None:
    order = sorted(range(len(collector.codes)), key=lambda i: collector.order[i], reverse=True)
    collector.codes = [collector.codes[i] for i in order]
    collector.order = [collector.order[i] for i in order]
    collector.trusted = [collector.trusted[i] for i in order]


def _newest_code(collector: _Collector) -> tuple[str, Any] | tuple[None, None]:
    """Newest keyword-anchored code, falling back to the newest loose one."""
    for (code, date, _body), trusted in zip(collector.codes, collector.trusted, strict=True):
        if trusted:
            return code, date
    if collector.codes:
        code, date, _body = collector.codes[0]
        return code, date
    return None, None


def _newest_is_fresh(collector: _Collector, fresh_seconds: float) -> bool:
    _code, date = _newest_code(collector)
    age = minutes_since(date)
    return age is not None and age * 60 <= fresh_seconds


def _code_arrived_after_baseline(collector: _Collector) -> bool:
    """True when the newest relevant code comes from a message newer than the first read."""
    if not collector.baseline_id or not collector.order:
        return False
    for rank, trusted in zip(collector.order, collector.trusted, strict=True):
        if trusted:
            return rank[0] > collector.baseline_id
    return collector.order[0][0] > collector.baseline_id



def _message_rank(message_id: object) -> int:
    return message_id if isinstance(message_id, int) else 0


def _timestamp(date: object) -> float:
    return date.timestamp() if hasattr(date, "timestamp") else 0.0


def _is_service_message(message: Any) -> bool:
    sender = getattr(message, "sender_id", None)
    if sender is None:
        sender = getattr(message, "from_id", None)
        sender = getattr(sender, "user_id", None)
    return sender == TELEGRAM_SERVICE_ID


async def two_factor_status(strses: str) -> tuple[bool, str]:
    """Return ``(enabled, hint)`` for the account's cloud password."""
    async with user_client(strses) as client:
        password = await client(GetPasswordRequest())
        return bool(getattr(password, "has_password", False)), getattr(password, "hint", None) or ""


async def terminate_other_sessions(strses: str) -> ActionResult:
    async with user_client(strses) as client:
        await client(ResetAuthorizationsRequest())
    return ActionResult(True, "🛑 All other sessions were terminated.")


async def logout_session(strses: str) -> ActionResult:
    async with user_client(strses) as client:
        ok = await client.log_out()
    return ActionResult(bool(ok), "🔓 Session logged out." if ok else "Could not log out the session.")


async def delete_account(strses: str, reason: str = "Apex String Control user request") -> ActionResult:
    async with user_client(strses) as client:
        try:
            await client(DeleteAccountRequest(reason))
        except Exception as exc:
            if type(exc).__name__ == "SessionPasswordNeededError":
                return ActionResult(
                    False,
                    "⚠️ This account has two-step verification enabled, so it cannot be "
                    "deleted from here. Disable 2FA first (or delete it in the app).",
                )
            raise
    return ActionResult(True, "💀 The account was deleted.")


def describe_session(raw: str) -> str:
    return inspect_session(raw).describe()


def convert_session(raw: str) -> tuple[str, str]:
    """Convert between formats. Returns ``(target_format, converted)``."""
    info = inspect_session(raw)
    if info.fmt == "telethon":
        return "pyrogram", to_pyrogram(raw, env.API_ID or 1)
    return "telethon", to_telethon(raw)


__all__ = [
    "Account",
    "ActionResult",
    "SessionHealth",
    "SessionUnauthorized",
    "account_from_user",
    "ask_session",
    "cached_code",
    "code_from_message",
    "ban_all",
    "broadcast_many",
    "convert_session",
    "delete_account",
    "delete_chat",
    "describe_session",
    "CodeHunt",
    "DeepSearch",
    "deep_code_search",
    "dialog_ids",
    "find_code",
    "fetch_account",
    "forget_session",
    "forget_cached_code",
    "join_chat",
    "leave_all",
    "leave_chat",
    "list_owned_channels",
    "logout_session",
    "OtpScan",
    "prepare_session",
    "recent_otp_codes",
    "remember_code",
    "scrape_and_invite",
    "session_error_hint",
    "set_admin",
    "stop_watcher",
    "terminate_other_sessions",
    "two_factor_status",
    "start_watcher",
    "user_client",
    "watcher_running",
]
