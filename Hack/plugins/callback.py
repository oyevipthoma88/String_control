"""The A-P session vault.

Every handler lives inside a Telethon conversation so prompts and answers are
scoped to the user. Destructive actions require an explicit typed confirmation.
"""

from __future__ import annotations

import logging
from contextlib import suppress

from telethon.tl.custom import Button

from Hack import bot
from Hack.core.utils import (
    chunk_text,
    esc,
    minutes_since,
    parse_target,
    relative_time,
    spaced_digits,
)
from Hack.functions import (
    ask_session,
    ban_all,
    broadcast_many,
    delete_account,
    delete_chat,
    dialog_ids,
    fetch_account,
    forget_session,
    join_chat,
    leave_all,
    leave_chat,
    list_owned_channels,
    logout_session,
    recent_otp_codes,
    scrape_and_invite,
    set_admin,
    terminate_other_sessions,
    two_factor_status,
)
from Hack.helpers import (
    DIV,
    ask_text,
    confirm,
    log_event,
    on_callback,
    progress_reporter,
)

LOG = logging.getLogger(__name__)

# A login code older than this is almost certainly not the one the user wants.
STALE_CODE_MINUTES = 15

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


@on_callback("D", letter="D")
async def otp_finder(event) -> None:
    async with bot.conversation(event.chat_id) as conv:
        session = await ask_session(conv)
        if not session:
            return
        status = await progress_reporter(conv, "🔍 Reading your Telegram service chat…")
        try:
            scan = await recent_otp_codes(session)
        except Exception as exc:
            return await _fail(conv, exc)

        account = f"\n👤 <i>{esc(scan.account)}</i>" if scan.account else ""
        chat = f"chat <code>{scan.peer_id or 'unknown'}</code> · {scan.scanned} messages"

        if not scan.peer_found:
            return await status(
                f"⚠️ <b>Telegram service chat not found</b>{account}\n\n{esc(scan.note)}"
            )
        if not scan.found:
            preview = "\n".join(f"• {esc(line)}" for line in scan.samples) or "• (no text messages)"
            hint = ""
            if scan.digit_messages == 0:
                hint = (
                    "• <b>None of these messages contain a digit</b> - the code was "
                    "delivered by SMS or to another account.\n"
                )
            if scan.service_messages == 0:
                hint += "• <b>No messages from the 777000 service account</b> in this chat.\n"
            return await status(
                f"ℹ️ <b>No login code found</b>{account}\n\n"
                f"Scanned {chat} in the Telegram chat.\n\n"
                f"<b>Newest messages (digits masked)</b>\n{preview}\n\n"
                + hint
                + "• Codes are <b>5 or 6 digits</b> - plain, grouped (<code>123 456</code>), "
                "spaced (<code>4 8 1 9 2 0</code>) or non-ASCII digits all work.\n"
                "• Request a fresh code, then tap <b>D</b> again."
            )

        code, when, _raw = scan.codes[0]
        age = minutes_since(when)
        aged = relative_time(when)
        lines = [
            f"<b>🔍 Login code</b>{account}",
            chat,
            DIV,
            f"<pre>{esc(spaced_digits(code))}</pre>",
            f"<code>{esc(code)}</code> — tap to copy · {len(code)} digits · {esc(aged)}",
        ]
        if age is not None and age > STALE_CODE_MINUTES:
            lines.append(
                f"⚠️ <b>Purana code</b> ({esc(aged)}) — naya code request karke "
                "<b>D</b> dabao."
            )
        older = scan.codes[1:4]
        if older:
            lines += [DIV, "<b>Older codes</b>"]
            lines += [
                f"• <code>{esc(value)}</code> — {esc(relative_time(moment))}"
                for value, moment, _body in older
            ]
        lines += [DIV, "<i>Tap D again to re-scan.</i>"]
        await status("\n".join(lines))
        await log_event("🔍 OTP scanned", await _sender(event))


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
