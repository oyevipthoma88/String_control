"""Configuration parsing."""

from __future__ import annotations

import pytest

import env


def test_empty_environment_yields_defaults():
    config = env.from_env({})
    assert config.api_id == 0
    assert config.sudoers == frozenset()
    assert config.disabled == frozenset()
    assert config.mongo_db == "HACK"
    assert config.session_ttl == 3600
    assert config.log_level == "INFO"


def test_full_environment_is_parsed():
    config = env.from_env(
        {
            "API_ID": " 12345 ",
            "API_HASH": "abcdef",
            "BOT_TOKEN": "1:token",
            "SUDOERS": "111, 222 333",
            "DISABLED": "c, j",
            "MONGO_URL": "mongodb://localhost",
            "LOG_GROUP_ID": "-100123",
            "MUST_JOIN": "@apex",
            "SESSION_TTL": "600",
            "LOG_LEVEL": "debug",
            "BROADCAST_DELAY": "0.5",
            "INVITE_LIMIT": "20",
        }
    )
    assert config.api_id == 12345
    assert config.sudoers == frozenset({111, 222, 333})
    assert config.disabled == frozenset({"C", "J"})
    assert config.log_group_id == -100123
    assert config.must_join == "@apex"
    assert config.session_ttl == 600
    assert config.log_level == "DEBUG"
    assert config.broadcast_delay == 0.5
    assert config.invite_limit == 20


def test_bot_session_has_whitespace_removed():
    config = env.from_env({"BOT_SESSION": "1 ab\ncd"})
    assert config.bot_session == "1abcd"


def test_invalid_api_id_is_reported():
    with pytest.raises(env.ConfigError):
        env.from_env({"API_ID": "not-a-number"})


def test_invalid_sudoer_is_reported():
    with pytest.raises(env.ConfigError):
        env.from_env({"SUDOERS": "111 abc"})


def test_invalid_float_is_reported():
    with pytest.raises(env.ConfigError):
        env.from_env({"BROADCAST_DELAY": "fast"})


def test_require_lists_every_missing_secret():
    config = env.from_env({})
    issues = config.problems()
    assert len(issues) == 3
    with pytest.raises(env.ConfigError) as excinfo:
        config.require()
    assert "API_ID" in str(excinfo.value)
    assert "BOT_TOKEN" in str(excinfo.value)


def test_require_passes_with_credentials():
    config = env.from_env(
        {"API_ID": "12345", "API_HASH": "abc", "BOT_TOKEN": "1:token"}
    )
    assert config.require() is config


def test_require_rejects_tiny_session_ttl():
    config = env.from_env(
        {"API_ID": "12345", "API_HASH": "abc", "BOT_TOKEN": "1:t", "SESSION_TTL": "5"}
    )
    with pytest.raises(env.ConfigError):
        config.require()


def test_is_owner():
    config = env.from_env({"SUDOERS": "42"})
    assert config.is_owner(42)
    assert not config.is_owner(43)
    assert not config.is_owner(None)


def test_parse_disabled_handles_mixed_separators():
    assert env.parse_disabled("A,B  c\nD") == frozenset({"A", "B", "C", "D"})
    assert env.parse_disabled("") == frozenset()
