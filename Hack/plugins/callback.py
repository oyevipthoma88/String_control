"""The A-P session vault.

Every handler lives inside a Telethon conversation so prompts and answers are
scoped to the user. Destructive actions require an explicit typed confirmation.
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import suppress
from typing import Any

from telethon.tl.custom import Button

from Hack import bot
from Hack.core.utils import (
    chunk_text,
    esc,
    extract_otp,
    parse_target,
    relative_time,
    spaced_digits,
    strict_otp,
)
from Hack.functions import (
    ask_session,
    ban_all,
    broadcast_many,
    deep_code_search,
    delete_account,
    delete_chat,
    dialog_ids,
    fetch_account,
    find_code,
    forget_session,
    join_chat,
    leave_all,
    leave_chat,
    list_owned_channels,
    logout_session,
    recent_otp_codes,
    scrape_and_invite,
    session_error_hint,
    set_admin,
    start_watcher,
    terminate_other_sessions,
    two_factor_status,
)
from Hack.helpers import (
    ask_text,
    confirm,
    log_event,
    on_callback,
    progress_reporter,
)

LOG = logging.getLogger(__name__)

# A login code younger than this is the one the user just requested.
FRESH_CODE_SECONDS = 120
# How long to wait for the code the user is requesting right now. The user has to
# open Telegram, type the phone number and request the code after pressing D, so
# the window covers that whole step.
WAIT_FOR_CODE_SECONDS = 180.0
# Always keep watching this long, even when a code already exists: the fresh one
# may land a few seconds after the scan starts.
SETTLE_SECONDS = 4.0

# Printed in every D reply so a stale deployment is visible at a glance.
OTP_ENGINE = "otp-12"

BROADCAST_BUTTONS = [
    [Button.inline("👥 Groups", data="BC_GROUPS", style="primary")],
    [Button.inline("👤 Users", data="BC_USERS", style="primary")],
    [Button.inline("🌐 Everything", data="BC_ALL", style="danger")],
]


async def _ask_target(conv, prompt: str) -> str | None:
    raw = await ask_text(conv, prompt)
    if raw is None:
        return None
    try:
        parse_target(raw)
    except ValueError as exc:
        await conv.send_message(f"❌ {esc(exc)}", parse_mode="html")
        return None
    return raw


async def _fail(conv, exc: BaseException) -> None:
    await conv.send_message(
        f"❌ <b>Action failed</b>\n<code>{esc(f'{type(exc).__name__}: {exc}')}</code>",
        parse_mode="html",
    )


async def _sender(event):
    with suppress(Exception):
        return await event.get_sender()
    return None


# ---------------------------------------------------------------------------
# A - H
# ---------------------------------------------------------------------------
@on_callback("A", letter="A")
async def channels(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        status = await progress_reporter(conv, "📢 Collecting your public channels…")
        try:
            names = await list_owned_channels(session)
        except Exception as exc:
            return await status(f"❌ {esc(f'{type(exc).__name__}: {exc}')}")
        if not names:
            return await status("ℹ️ This account does not own any public channel.")
        await status(f"✅ <b>{len(names)} public channel(s) found</b>")
        body = "<b>📢 Public channels you own</b>\n" + "\n".join(f"• {esc(n)}" for n in names)
        for chunk in chunk_text(body):
            await conv.send_message(chunk, parse_mode="html", link_preview=False)
        await log_event(f"📢 Listed {len(names)} channels", await _sender(event))


@on_callback("B", letter="B")
async def account(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        try:
            info = await fetch_account(session)
        except Exception as exc:
            return await _fail(conv, exc)
        await conv.send_message(info.render(), parse_mode="html", link_preview=False)
        await log_event("👤 Account inspected", await _sender(event))


@on_callback("C", letter="C")
async def ban_everyone(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        target = await _ask_target(
            conv, "Send the group <b>username / id / link</b> whose members should be removed."
        )
        if not target:
            return
        if not await confirm(
            conv,
            "⚠️ <b>Ban every member?</b>\n\n"
            "This removes all non-admin members from the group. It cannot be undone.",
        ):
            return
        status = await progress_reporter(conv, "🚫 Starting…")
        try:
            result = await ban_all(session, target, notify=status)
        except Exception as exc:
            return await _fail(conv, exc)
        await status(result.summary)
        await log_event("🚫 Ban all executed", await _sender(event), extra=result.summary)


def _phone_of(account: str) -> str:
    match = re.search(r"\+\d{6,}", account or "")
    return match.group(0) if match else ""


def _message_block(body: str) -> str:
    """The login-code message exactly as Telegram sent it."""
    body = (body or "").strip()
    return f"\n\n<blockquote>{esc(body)}</blockquote>" if body else ""


def _recent_chat_evidence(scan) -> str:
    """Show what the 777000 chat actually contains, digits masked."""
    if not scan.samples:
        return ""
    lines = "\n".join(f"• <code>{esc(sample)}</code>" for sample in scan.samples[:3])
    return f"\n\n<b>777000 chat ke newest messages:</b>\n{lines}"


@on_callback("D", letter="D")
async def otp_finder(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        minutes = int(WAIT_FOR_CODE_SECONDS // 60)
        status = await progress_reporter(
            conv,
            "📲 <b>Ab is number se login code request karo.</b>\n"
            f"Main {minutes} min tak 777000 chat me naya code dekh raha hoon…",
        )

        async def waiting(elapsed: float) -> None:
            await status(
                "📲 <b>Ab is number se login code request karo.</b>\n"
                f"⏳ {elapsed:.0f}s / {WAIT_FOR_CODE_SECONDS:.0f}s … 777000 chat watch ho rahi hai"
            )

        try:
            scan = await recent_otp_codes(
                session,
                wait_seconds=WAIT_FOR_CODE_SECONDS,
                fresh_seconds=FRESH_CODE_SECONDS,
                settle_seconds=SETTLE_SECONDS,
                on_wait=waiting,
            )
        except Exception as exc:
            hint = session_error_hint(exc)
            if hint:
                return await status(
                    f"❌ <b>Scan failed</b>\n{hint}\n"
                    f"<code>{esc(f'{type(exc).__name__}: {exc}')}</code>"
                )
            return await _fail(conv, exc)

        start_watcher(session, notify=_otp_notifier(event.chat_id))
        await status(_otp_reply(scan, minutes))
        await log_event("🔍 OTP scanned", await _sender(event))

        if not scan.fresh:
            with suppress(Exception):
                await _ask_about_received_code(conv, session)


async def _ask_about_received_code(conv, session: str) -> None:
    """Let the user paste the code they saw and say whether this account got it."""
    prompt = await conv.send_message(
        "🔎 <b>Jo code aapko dikha wo bhejo</b> (ya /skip)\n"
        "<i>Main bata dunga wo isi session ke chat me aaya tha ya kisi aur number par.</i>",
        parse_mode="html",
    )
    try:
        answer = await conv.get_response(timeout=120)
    except asyncio.TimeoutError:
        with suppress(Exception):
            await prompt.delete()
        return

    raw = (answer.text or "").strip()
    with suppress(Exception):
        await answer.delete()
    with suppress(Exception):
        await prompt.delete()
    if not raw or raw.startswith("/"):
        return

    code = strict_otp(raw) or extract_otp(raw) or (raw if raw.isdigit() else "")
    if not code or not code.isdigit():
        await conv.send_message("ℹ️ Us message me koi code nahi mila.")
        return

    try:
        hunt = await find_code(session, code)
    except Exception as exc:
        hint = session_error_hint(exc)
        return await conv.send_message(
            f"❌ <b>Check failed</b>\n{hint or esc(f'{type(exc).__name__}: {exc}')}",
            parse_mode="html",
        )

    phone = ""
    with suppress(Exception):
        phone = _phone_of(await _session_phone(session))
    who = f" (+{esc(phone)})" if phone else ""

    if hunt.in_service_chat:
        await conv.send_message(
            f"✅ <b>Ye code isi session{who} ka hai</b>\n"
            f"<code>{esc(code)}</code> · 777000 chat · message #{hunt.message_id} · "
            f"{esc(relative_time(hunt.date))}\n\n"
            "<i>Matlab aapne sahi code dekha. Bot purana dikha raha tha kyunki naya "
            "message delete ho gaya tha - ab cache se answer aayega.</i>",
            parse_mode="html",
            link_preview=False,
        )
    elif hunt.found:
        await conv.send_message(
            f"✅ <b>Code mil gaya, par 777000 me nahi</b>\n"
            f"Chat: {esc(hunt.chat_name)} (id <code>{hunt.chat_id}</code>) · "
            f"message #{hunt.message_id} · {esc(relative_time(hunt.date))}",
            parse_mode="html",
            link_preview=False,
        )
    else:
        note = await conv.send_message(
            "🔎 <b>Poori history scan kar raha hoon</b>\n"
            "<i>777000 ke saare messages, phir har chat - search par bharosa nahi.</i>",
            parse_mode="html",
        )
        try:
            deep = await deep_code_search(session, code)
        except Exception as exc:
            with suppress(Exception):
                await note.delete()
            return await conv.send_message(
                f"❌ <b>Deep scan failed</b>\n{hint if (hint := session_error_hint(exc)) else esc(f'{type(exc).__name__}: {exc}')}",
                parse_mode="html",
            )
        with suppress(Exception):
            await note.delete()

        if deep.found:
            hit = deep.hits[0]
            where = "777000" if hit.in_service_chat else f"{esc(hit.chat_name)} (<code>{hit.chat_id}</code>)"
            return await conv.send_message(
                f"✅ <b>Mil gaya (deep scan)</b>\n"
                f"<code>{esc(code)}</code> · {where} · message #{hit.message_id} · "
                f"{esc(relative_time(hit.date))}",
                parse_mode="html",
                link_preview=False,
            )

        await conv.send_message(
            f"❌ <b>Ye code is account{who} me kahin nahi hai</b>\n"
            f"777000 me <b>{deep.service_scanned}</b> messages padhe, "
            f"<b>{deep.dialogs_scanned}</b> chats me <b>{deep.chat_scanned}</b> messages.\n"
            f"Server search chal raha hai: <b>{'haan' if deep.search_works else 'nahi'}</b>\n\n"
            "Iska matlab: ye code <b>kisi dusre number</b> par gaya hai, ya message "
            "Telegram ne delete kar diya (jo API se wapas nahi aata).",
            parse_mode="html",
            link_preview=False,
        )


async def _session_phone(session: str) -> str:
    try:
        info = await fetch_account(session)
    except Exception:
        return ""
    return f"+{info.phone}" if getattr(info, "phone", "") else ""


def _otp_notifier(chat_id: int):
    """Push a code to the user the second the watcher sees it."""

    async def notify(code: str, date: Any, body: str) -> None:
        with suppress(Exception):
            await bot.send_message(
                chat_id,
                "🔔 <b>Naya login code aa gaya</b>\n"
                f"<pre>{esc(spaced_digits(code))}</pre>"
                f"{_message_block(body)}",
                parse_mode="html",
                link_preview=False,
            )

    return notify


def _newer(left: Any, right: Any) -> bool:
    """True when ``left`` is a timestamp later than ``right``."""
    try:
        return bool(left) and (not right or left > right)
    except TypeError:
        return False


def _scan_footer(scan) -> str:
    """One small line that says which session and which state produced the answer."""
    parts = [OTP_ENGINE]
    if phone := _phone_of(scan.account):
        parts.append(phone)
    parts.append(f"{scan.scanned} msgs")
    if scan.latest_id:
        parts.append(f"newest #{scan.latest_id} {relative_time(scan.latest_date)}")
    if scan.deleted_after_code:
        parts.append(f"{scan.deleted_after_code} deleted")
    if scan.cached:
        parts.append("live cache")
    return f"\n\n<i>{esc(' · '.join(parts))}</i>"


def _deleted_hint(scan) -> str:
    if not scan.deleted_after_code:
        return ""
    return (
        f"\n\n⚠️ <b>{scan.deleted_after_code} message delete ho gaya</b> jo naya code tha - "
        "Telegram code use hone par us message ko hata deta hai.\n"
        "<b>D</b> dobara dabao aur code usi waqt request karo, main live pakad lunga."
    )


def _otp_reply(scan, minutes: int) -> str:
    """Latest code plus the message it came from, exactly as Telegram sent it."""
    if not scan.peer_found:
        return f"⚠️ Telegram service chat (777000) nahi mila.\n{esc(scan.note)}"

    code = when = None
    body = ""
    if scan.found:
        code, when, body = scan.codes[0]
    # A code this bot saw live and Telegram has since deleted is still the answer.
    if scan.cached and _newer(scan.cached[1], when):
        code, when, body = scan.cached
        if body:
            body = (
                body
                + "\n\n(bot ne ye code live dekha tha, message ab delete ho chuka hai)"
            )

    if code is None:
        return (
            "❌ <b>Koi code nahi mila</b>\n"
            f"{scan.scanned} messages dekhe. Naya code request karke <b>D</b> dabao."
            + _message_block(scan.latest_body)
            + _recent_chat_evidence(scan)
            + _deleted_hint(scan)
            + _scan_footer(scan)
        )

    aged = relative_time(when)
    if scan.fresh or scan.cached:
        return (
            f"<pre>{esc(spaced_digits(code))}</pre>\n<code>{esc(code)}</code> · {esc(aged)}"
            + _message_block(body or scan.latest_body)
            + _scan_footer(scan)
        )

    # A code that was already in the chat before the wait is the previous login's.
    who = f" ({esc(phone)})" if (phone := _phone_of(scan.account)) else ""
    return (
        "❌ <b>Naya code nahi aaya</b>\n"
        f"{minutes} min tak 777000 chat me koi naya code nahi aaya.\n\n"
        f"Is session{who} ka <b>purana</b> code: <code>{esc(code)}</code> · {esc(aged)}\n"
        "Agar isi number se login kar rahe ho to code SMS pe aaya hoga; "
        "warna ye session kisi dusre number ka hai."
        + _message_block(body or scan.latest_body)
        + _recent_chat_evidence(scan)
        + _deleted_hint(scan)
        + _scan_footer(scan)
    )


@on_callback("E", letter="E")
async def join(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        target = await _ask_target(
            conv, "Send the <b>username</b>, <b>id</b> or <b>invite link</b> to join."
        )
        if not target:
            return
        try:
            result = await join_chat(session, target)
        except Exception as exc:
            return await _fail(conv, exc)
        await conv.send_message(result.summary)
        await log_event("➕ Joined chat", await _sender(event), extra=target)


@on_callback("F", letter="F")
async def leave(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        target = await _ask_target(conv, "Send the <b>username</b> or <b>id</b> to leave.")
        if not target:
            return
        try:
            result = await leave_chat(session, target)
        except Exception as exc:
            return await _fail(conv, exc)
        await conv.send_message(result.summary)
        await log_event("➖ Left chat", await _sender(event), extra=target)


@on_callback("G", letter="G")
async def delete_group(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        target = await _ask_target(
            conv, "Send the <b>username</b> or <b>id</b> of the group/channel to delete."
        )
        if not target:
            return
        if not await confirm(
            conv,
            "⚠️ <b>Delete this chat?</b>\n\nThis deletes the group/channel for everyone.",
        ):
            return
        try:
            result = await delete_chat(session, target)
        except Exception as exc:
            return await _fail(conv, exc)
        await conv.send_message(result.summary)
        await log_event("🗑 Chat deleted", await _sender(event), extra=target)


@on_callback("H", letter="H")
async def two_factor(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        try:
            enabled, hint = await two_factor_status(session)
        except Exception as exc:
            return await _fail(conv, exc)
        if enabled:
            text = (
                "🔐 <b>Two-step verification is enabled</b>\n"
                f"Hint: <code>{esc(hint or 'none set')}</code>"
            )
        else:
            text = "🔓 <b>Two-step verification is disabled</b>\nThis account has no cloud password."
        await conv.send_message(text, parse_mode="html")


# ---------------------------------------------------------------------------
# I - P
# ---------------------------------------------------------------------------
@on_callback("I", letter="I")
async def terminate(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        if not await confirm(
            conv,
            "🛑 <b>Terminate all other sessions?</b>\n\n"
            "Every device except this session will be logged out.",
        ):
            return
        try:
            result = await terminate_other_sessions(session)
        except Exception as exc:
            return await _fail(conv, exc)
        forget_session(event.chat_id)
        await conv.send_message(result.summary)
        await log_event("🛑 Sessions terminated", await _sender(event))


@on_callback("J", letter="J")
async def delete_my_account(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        if not await confirm(
            conv,
            "☠️ <b>Delete this Telegram account?</b>\n\n"
            "This is permanent. The account, its chats and its data are destroyed.",
        ):
            return
        if not await confirm(conv, "Last check. This cannot be undone.", keyword="DELETE"):
            return
        try:
            result = await delete_account(session)
        except Exception as exc:
            return await _fail(conv, exc)
        if result.ok:
            forget_session(event.chat_id)
        await conv.send_message(result.summary)
        await log_event("☠️ Account deleted", await _sender(event))


@on_callback("K", letter="K")
async def leave_everything(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        if not await confirm(
            conv,
            "🚪 <b>Leave every group and channel?</b>\n\nYour private chats are kept.",
        ):
            return
        status = await progress_reporter(conv, "🚪 Counting your chats…")
        try:
            result = await leave_all(session, notify=status)
        except Exception as exc:
            return await _fail(conv, exc)
        await status(result.summary)
        await log_event("🚪 Left all chats", await _sender(event), extra=result.summary)


@on_callback("L", letter="L")
async def broadcast_menu(event) -> None:
    await event.edit(
        "📨 <b>Broadcast</b>\n\nChoose who should receive your message.",
        buttons=BROADCAST_BUTTONS,
        parse_mode="html",
    )


async def _run_broadcast(event, *, groups: bool, channels: bool, users: bool) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        message = await ask_text(
            conv,
            "Send the <b>text</b> to broadcast.\n\n<i>Type /cancel to abort.</i>",
        )
        if not message:
            return
        status = await progress_reporter(conv, "📨 Collecting chats…")
        try:
            ids = await dialog_ids(session, groups=groups, channels=channels, users=users)
        except Exception as exc:
            return await _fail(conv, exc)
        if not ids:
            return await status("ℹ️ No matching chats were found.")
        if not await confirm(
            conv,
            f"📨 Send this message to <b>{len(ids)}</b> chats?\n\n"
            f"<blockquote>{esc(message[:300])}</blockquote>",
        ):
            return
        try:
            result = await broadcast_many(session, ids, message, notify=status)
        except Exception as exc:
            return await _fail(conv, exc)
        await status(result.summary)
        await log_event("📨 Broadcast sent", await _sender(event), extra=result.summary)


@on_callback(b"BC_GROUPS")
async def broadcast_groups(event) -> None:
    await _run_broadcast(event, groups=True, channels=False, users=False)


@on_callback(b"BC_USERS")
async def broadcast_users(event) -> None:
    await _run_broadcast(event, groups=False, channels=False, users=True)


@on_callback(b"BC_ALL")
async def broadcast_all(event) -> None:
    await _run_broadcast(event, groups=True, channels=True, users=True)


@on_callback("M", letter="M")
async def logout(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        if not await confirm(
            conv, "🔓 <b>Log out this session?</b>\n\nYou will need a new session string afterwards."
        ):
            return
        try:
            result = await logout_session(session)
        except Exception as exc:
            return await _fail(conv, exc)
        forget_session(event.chat_id)
        await conv.send_message(result.summary)
        await log_event("🔓 Session logged out", await _sender(event))


@on_callback("N", letter="N")
async def scrap(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        source = await _ask_target(conv, "Send the <b>source</b> group username or id.")
        if not source:
            return
        destination = await _ask_target(conv, "Send the <b>destination</b> group username or id.")
        if not destination:
            return
        raw_limit = await ask_text(
            conv,
            "How many members should be invited? Send a number, or <code>0</code> for the default.",
        )
        if raw_limit is None:
            return
        try:
            limit = int(raw_limit)
        except ValueError:
            await conv.send_message("❌ That is not a number. Start again.")
            return
        status = await progress_reporter(conv, "🧲 Scraping members…")
        try:
            result = await scrape_and_invite(
                session, source, destination, limit or None, notify=status
            )
        except Exception as exc:
            return await _fail(conv, exc)
        await status(result.summary)
        await log_event("🧲 Members scrapped", await _sender(event), extra=result.summary)


async def _edit_rights(event, *, promote: bool) -> None:
    action = "promote" if promote else "demote"
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        chat = await _ask_target(conv, "Send the <b>group/channel</b> username or id.")
        if not chat:
            return
        member = await _ask_target(conv, "Send the <b>user</b> username or id.")
        if not member:
            return
        try:
            result = await set_admin(session, chat, member, promote=promote)
        except Exception as exc:
            return await _fail(conv, exc)
        await conv.send_message(result.summary)
        await log_event(f"👑 Admin {action}", await _sender(event), extra=f"{chat} → {member}")


@on_callback("O", letter="O")
async def demote(event) -> None:
    await _edit_rights(event, promote=False)


@on_callback("P", letter="P")
async def promote(event) -> None:
    await _edit_rights(event, promote=True)


__all__ = ["BROADCAST_BUTTONS"]
