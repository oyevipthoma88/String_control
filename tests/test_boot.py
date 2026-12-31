"""Startup wiring, verified in a real subprocess (no network involved)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(extra_env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "PYTHONPATH": str(ROOT),
        "PYTHONUNBUFFERED": "1",
        **extra_env,
    }
    return subprocess.run(
        [sys.executable, "-m", "Hack"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_missing_credentials_exit_with_an_error():
    result = _run({"API_ID": "", "API_HASH": "", "BOT_TOKEN": ""})
    assert result.returncode == 1
    assert "Configuration error" in result.stderr + result.stdout
    assert "API_ID" in result.stderr + result.stdout


def test_invalid_api_id_is_rejected_before_connecting():
    result = _run({"API_ID": "abc", "API_HASH": "x" * 32, "BOT_TOKEN": "1:abc"})
    assert result.returncode == 1
    assert "API_ID" in result.stderr + result.stdout


def test_invalid_config_fails_fast_without_touching_the_network():
    result = _run({"API_ID": "", "API_HASH": "", "BOT_TOKEN": "123:abc"})
    combined = result.stderr + result.stdout
    assert result.returncode == 1
    assert "API_ID" in combined and "API_HASH" in combined
    assert "Connecting to" not in combined


def test_start_failure_messages_are_actionable():
    from Hack.__main__ import _describe_start_failure

    api = type("ApiIdInvalidError", (Exception,), {})("bad")
    token = type("AccessTokenInvalidError", (Exception,), {})("bad")
    auth = type("AuthKeyUnregisteredError", (Exception,), {})("bad")

    assert "my.telegram.org" in _describe_start_failure(api)
    assert "BotFather" in _describe_start_failure(token)
    assert "BOT_SESSION" in _describe_start_failure(auth)
    assert "Cannot reach Telegram" in _describe_start_failure(OSError("no route"))
    assert "ValueError: boom" in _describe_start_failure(ValueError("boom"))
