"""Test bootstrap.

The bot modules read configuration at import time, so the environment is
populated with harmless placeholder credentials before anything is imported.
No test ever contacts Telegram.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("API_ID", "12345")
os.environ.setdefault("API_HASH", "0123456789abcdef0123456789abcdef")
os.environ.setdefault("BOT_TOKEN", "123456:AAH-placeholder-token")
os.environ.setdefault("LOG_GROUP_ID", "0")
os.environ.setdefault("MONGO_URL", "")


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_auto_watch(monkeypatch):
    """Tests must never open a real Telegram client for the otp watcher."""
    from Hack.functions import func

    monkeypatch.setattr(func, "AUTO_WATCH", False)
