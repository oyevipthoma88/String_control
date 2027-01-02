# 🛡️ Apex String Control

**Inspect, convert and manage Telegram sessions from one bot.**

[![CI](https://github.com/oyevipthoma88/String_control/actions/workflows/ci.yml/badge.svg)](https://github.com/oyevipthoma88/String_control/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-blue.svg)](pyproject.toml)
[![Tests](https://img.shields.io/badge/tests-258%20passing-brightgreen.svg)](tests)

A Telegram bot that takes a **Telethon** (`1…`) or **Pyrogram** (base64url) string
session and runs account tools against it: account inspection, session revocation,
chat management and broadcasts.

Sessions are parsed in-process, cached in memory with a TTL, never written to disk
and never echoed back in logs.

## Features

| Key | Action |
| --- | --- |
| **A** | 📢 Channels — public channels the account owns |
| **B** | 👤 Account — id, name, phone, datacenter, premium |
| **C** | 🚫 Ban all — remove every non-admin member of a group |
| **D** | 🔍 OTP finder — newest 5/6 digit code from the `777000` chat, shown as `5 1 3 4 2 5` |
| **E** | ➕ Join — group, channel or invite link |
| **F** | ➖ Leave — leave a chat |
| **G** | 🗑 Delete — delete a group/channel you own |
| **H** | 🔐 2FA — is two-step enabled, and its hint |
| **I** | 🛑 Terminate — log out every other session |
| **J** | ☠️ Delete account — permanent, double confirmation |
| **K** | 🚪 Leave all — leave every group and channel |
| **L** | 📨 Broadcast — message your groups/users/everything |
| **M** | 🔓 Logout — end the current session |
| **N** | 🧲 Scrap — copy members of one chat into another |
| **O** | ⬇️ Demote — remove admin rights |
| **P** | ⬆️ Promote — grant admin rights |

Plus:

* `/start`, `/help`, `/hack`, `/session`, `/session clear`, `/cancel`, `/ping`
* OTP finder reads the **service account (id 777000)** (main dialog list *and* the
  archive), never the `@telegram` news channel, keeps only the **newest** code
  (ordered by message id, so a code from 5 seconds ago wins) and prints it as
  `5 1 3 4 2 5` plus a tap-to-copy form with its age
* only messages that actually say `Login code:` are trusted; IPv4 addresses such
  as `5.19.71.3` (six digits once dots are dropped) are never read as a code
* every tap says "request the code now" and then **listens for 3 minutes** on the
  `777000` chat (live `NewMessage` update plus a 2 s poll fallback) for a message
  newer than the one already there, so the answer is the code the user just
  requested
* an old code is never shown as *the* code: when nothing new arrives the reply
  says so, names the session's phone number, shows the previous code only as
  "purana" with its age, and lists the newest `777000` messages (digits masked)
  so a code sent by SMS or a session of another number is obvious
* `/convert` — **Pyrogram ⇄ Telethon** conversion, no external service needed
* `/panel` — owner panel: start text/picture, support link, force-sub channels,
  maintenance switch, live stats and a broadcast composer
* Force-subscribe gate with a *Verify* button
* Per-letter module switch (`DISABLED="C,J"`)

## Requirements

* Python **3.10+** (CI runs 3.10, 3.11 and 3.12)
* Telegram `API_ID` / `API_HASH` from [my.telegram.org](https://my.telegram.org)
* A bot token from [@BotFather](https://t.me/BotFather)
* MongoDB *(optional — needed for user stats, persistent settings and broadcasts)*

## Quick start

```bash
git clone https://github.com/oyevipthoma88/String_control.git
cd String_control

python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp example.env .env
$EDITOR .env            # API_ID, API_HASH, BOT_TOKEN, SUDOERS

python3 -m Hack
```

Deploy: the `Procfile` runs `python3 -m Hack`, so Heroku/Railway/Render only need
the environment variables above. On a VPS, run it under systemd or `tmux`.

## Configuration

All variables are documented in [`example.env`](example.env). Only three are
mandatory; everything else has a safe default and the bot logs a clear message
when something is missing or malformed.

| Variable | Required | Default | Purpose |
| --- | :---: | --- | --- |
| `API_ID` / `API_HASH` | ✅ | — | Telegram API credentials |
| `BOT_TOKEN` | ✅ | — | Bot token |
| `SUDOERS` | — | empty | Owner IDs (space/comma separated) |
| `MONGO_URL` / `MONGO_DB` | — | `HACK` | Persistence |
| `LOG_GROUP_ID` | — | `0` | Action/error log channel |
| `MUST_JOIN` / `MUST_JOIN_2` | — | empty | Force-subscribe channels |
| `DISABLED` | — | empty | Disabled menu letters, e.g. `C,J` |
| `START_PIC` | — | empty | Start screen image URL |
| `SESSION_TTL` | — | `3600` | Session cache lifetime (seconds) |
| `LOG_LEVEL` | — | `INFO` | Log verbosity |
| `BROADCAST_DELAY` / `ACTION_DELAY` | — | `1.0` | Anti-flood pacing |
| `INVITE_LIMIT` | — | `150` | Max members copied by "Scrap" |

## Session formats

The bot understands both formats and converts between them without needing the
Pyrogram library installed:

| Format | Layout | Notes |
| --- | --- | --- |
| Telethon | `"1"` + urlsafe base64 of `>B{4,16}sH256s` | 263 bytes (IPv4) / 275 (IPv6), keeps `=` padding |
| Pyrogram v1 | urlsafe base64 of `>B?256sI?` / `>B?256sQ?` | 263 / 267 bytes, padding stripped |
| Pyrogram v2 | urlsafe base64 of `>BI?256sQ?` | 271 bytes |
| Pyrogram forks | 290 / 294 / 322 / 326 byte variants | extra leading byte and optional CRC |

Pasted strings may contain newlines, backticks, quotes or the standard (non-URL
safe) base64 alphabet — all of that is normalised before parsing.

## Project layout

```
Hack/
├── __init__.py        # client construction + runtime state (no network on import)
├── __main__.py        # startup, signal handling, graceful shutdown
├── core/
│   ├── session_utils.py  # parse / validate / convert session strings
│   ├── sessions.py       # bounded TTL cache for user sessions
│   ├── utils.py          # text, target parsing, OTP extraction, flood-wait retry
│   └── errors.py         # redacting error reporter + log-group forwarder
├── database/          # MongoDB users/settings (legacy collection names kept)
├── functions/func.py  # all Telegram actions (user sessions)
├── helpers.py         # UI, callback decorator, safe senders, confirmations
└── plugins/           # start, callback (A–P), owner panel, force-sub, broadcast, UI
tests/                 # pytest suite (no network required)
```

## Tests

```bash
pip install -r requirements-dev.txt
ruff check .
pytest
```

The suite covers session parsing/conversion (cross-checked against Telethon's own
`StringSession`), the settings cache, force-subscribe parsing, menu/registry
integrity, secret redaction, and the destructive action loops (ban/leave/invite/
broadcast) against an in-process fake Telegram client. No test needs Telegram
credentials or network access.

## Security model

* Session strings are **only** kept in RAM, bounded to 5000 entries, and expire
  after `SESSION_TTL` of inactivity. `/session clear` removes yours immediately.
* Sessions and other long base64 blobs are redacted (`<redacted-session>`) before
  anything is written to the log channel.
* The bot does **not** forward user messages to the log channel.
* Destructive actions (ban all, delete chat, terminate, delete account, leave all,
  logout, broadcast) require a typed confirmation; deleting an account requires
  typing `DELETE`.
* Force-subscribe checks fail open only for invite-only channels, which a bot
  cannot verify by design.

> ⚠️ A session string is a full login. Only use this bot with accounts you own,
> and keep `SUDOERS` limited to people you trust.

## License

MIT


* every D reply ends with the **whole login-code message, verbatim**
  (`Login code: 995497. Do not give this code to anyone…`), so the code is
  readable even if extraction ever breaks

### Why a code can be missing: Telegram deletes the message

A login-code message in the `777000` chat is removed once the code is used, so a
gap in the message ids is normal - in the reporting account ids `11973..11976`
were exactly such deleted codes. D now handles that in three ways:

* `OtpScan.deleted_after_code` counts the ids that must have sat above the newest
  code and are gone; the reply then says `N message delete ho gaya` and asks for a
  fresh tap so the code is caught live
* the code the bot saw is kept in memory for 15 minutes (`func.cached_code`), so a
  code whose message is deleted right after delivery is still answered
* the footer of every reply names the build, the session phone, the newest message
  id and the deleted count, e.g.
  `otp-12 · +996704787850 · 20 msgs · newest #11977 12 h ago · 4 deleted`
  - if that footer shows an old id while a code was just requested, the session
  belongs to a different account

### Code check: is the code I received even from this account?

When D cannot see a fresh code it asks for the code the user actually received and
answers with `func.find_code`, which searches the service chat (newest 200
messages) and then every other chat of the account (150 chats, 8 messages each):

* `✅ Ye code isi session (+91...) ka hai` - 777000 chat, message id, age
* `✅ Code mil gaya, par 777000 me nahi` - which chat holds it
* `❌ Ye code is account me kahin nahi hai` - the code was delivered to another
  number, so the right session belongs to that number

This is the only check that separates "the bot is broken" from "the code was sent
to a different account", and it is why a wrong OTP is no longer a guess.

### Live watcher: the only thing that catches a code before it is deleted

Telegram removes a login-code message the moment the code is used, and the id then
disappears entirely above the newest message - nothing to scan, no gap to see.
Reading history can therefore never be enough: in the reporting account the newest
message is `#7445` while the code the user received arrived and vanished above it.

So `func.start_watcher(session)` keeps one Telethon client connected per session
(`WATCH_SECONDS = 1800`, at most `MAX_WATCHERS = 20`), seeds the cache from the
chat, and listens on `events.NewMessage(chats=[777000])`. Every code it sees goes
into `remember_code`, and `cached_code` hands it back for 15 minutes - so `D`
answers with the code even after the message is gone:

```
<pre>5 5 7 8 1 5</pre>
<code>557815</code> · just now
<blockquote>Login code: 557815. ... (bot ne ye code live dekha tha, message ab delete ho chuka hai)</blockquote>
<i>otp-12 · +919079989153 · 100 msgs · newest #7445 39 min ago · live cache</i>
```

The watcher starts as soon as a session is accepted, restarts on every `D`, and is
stopped by `/session clear` (`func.stop_watcher`). It is best effort by design: a
dead watcher never breaks a scan.

### Pushed the moment it lands

`start_watcher(session, notify=...)` accepts an async callable `(code, date, body)`
that is called the instant a code arrives, so the user does not have to press
anything after requesting it:

```
🔔 Naya login code aa gaya
5 5 7 8 1 5
<blockquote>Login code: 557815. Do not give this code to anyone...</blockquote>
```

Pressing `D` again extends the window (`_WATCH_DEADLINE`) instead of opening a
second client, and a session whose auth key was reset now gets a plain
`log in again and send a fresh session string` hint instead of a stack trace.

### Never two clients for one session

Telegram revokes an auth key the moment the same session string is used from two
places at once (`AuthKeyDuplicated` / `AuthKeyUnregistered`), and it does not come
back. `user_client` therefore keeps exactly **one** client per session string
(`_SESSION_CLIENTS`, guarded by `_SESSION_LOCKS`): the watcher holds it, every scan
reuses it, and it is closed only when nothing is watching. Concurrent scans share
the connection instead of racing for the key.
