# AGENTS.md

Repository memory for coding agents working on **Apex String Control**.

## What this is

A Telethon-based Telegram bot that takes a **user** session string (Telethon or
Pyrogram format) and runs account tools: inspect account, convert sessions,
terminate sessions, ban/leave/delete chats, broadcast, copy members.

## Commands

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

ruff check .            # must pass
pytest                  # must pass (no network/credentials needed)
python -m compileall -q Hack env.py logger.py
python -m Hack          # run the bot (needs API_ID/API_HASH/BOT_TOKEN)
```

## Layout

- `env.py` — all configuration, env-driven. Module-level snapshot + `env.CONFIG`.
  `Config.require()` is only called at startup, so importing never needs secrets.
- `logger.py` — logging setup and `LOGGER(name)`.
- `Hack/__init__.py` — builds the `bot` client and `STATE`; no network on import.
- `Hack/__main__.py` — startup, signal handling, graceful shutdown.
- `Hack/core/session_utils.py` — session parse/validate/convert (all base64 and
  Pyrogram layout handling lives here; never duplicate it).
- `Hack/core/sessions.py` — bounded TTL cache of user session strings (RAM only).
- `Hack/core/utils.py` — text/target/OTP helpers, flood-wait helper.
- `Hack/core/errors.py` — redacting error reporter + log-group forwarder.
- `Hack/database/` — Motor wrapper; collections `usersdb` and `settings` keep
  their historical names for data compatibility.
- `Hack/functions/func.py` — every Telegram action; returns `ActionResult`.
- `Hack/helpers.py` — menus, `on_callback` decorator (all gating lives here),
  confirmations, media sender, log mirror.
- `Hack/plugins/` — `start`, `callback` (keys A–P), `owner_panel`, `force_sub`,
  `broadcast`, `ui_handlers`, `error_handler`.

## Conventions and invariants

- Never log or forward a session string: use `core.errors.sanitize` /
  `helpers.log_event`.
- Destructive actions must go through `helpers.confirm` (account deletion twice).
- Every inline button is registered through `helpers.on_callback`, which answers
  the callback exactly once, enforces `DISABLED`/maintenance/force-sub, and
  reports exceptions. Handlers must not call `event.answer` themselves.
- `force_sub.check` returns `(allowed, missing_ident)`; invite-only channels are
  unverifiable by bots and treated as satisfied.
- New UI copy uses HTML (`parse_mode="html"`) and escapes user data with
  `core.utils.esc`.
- Tests use `tests/session_fixtures.py` builders; the fake Telegram client in
  `tests/test_actions.py` is the pattern for testing new actions.
