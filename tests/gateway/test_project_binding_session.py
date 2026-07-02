"""Gateway session persistence tests for Soul project binding metadata."""

from __future__ import annotations

from datetime import datetime

from gateway.config import GatewayConfig, Platform
from gateway.run import GatewayRunner
from gateway.session import (
    SessionEntry,
    SessionSource,
    build_session_context,
    build_session_context_prompt,
)
from gateway.session_context import get_session_env


def _entry(**kwargs):
    base = {
        "session_key": "agent:main:telegram:dm:chat:user",
        "session_id": "sess-1",
        "created_at": datetime.fromisoformat("2026-07-02T09:00:00"),
        "updated_at": datetime.fromisoformat("2026-07-02T09:01:00"),
        "origin": SessionSource(platform=Platform.TELEGRAM, chat_id="chat", user_id="user"),
    }
    base.update(kwargs)
    return SessionEntry(**base)


def test_old_session_dict_without_project_fields_loads():
    data = _entry().to_dict()
    data.pop("soul_project_key", None)
    data.pop("soul_project_path", None)
    data.pop("soul_project_bound_at", None)

    loaded = SessionEntry.from_dict(data)

    assert loaded.soul_project_key is None
    assert loaded.soul_project_path is None
    assert loaded.soul_project_bound_at is None


def test_project_fields_round_trip_when_present():
    entry = _entry(
        soul_project_key="hermes-agent",
        soul_project_path="/tmp/hermes-agent",
        soul_project_bound_at="2026-07-02T09:02:00Z",
    )

    loaded = SessionEntry.from_dict(entry.to_dict())

    assert loaded.soul_project_key == "hermes-agent"
    assert loaded.soul_project_path == "/tmp/hermes-agent"
    assert loaded.soul_project_bound_at == "2026-07-02T09:02:00Z"


def test_two_session_entries_can_hold_different_projects():
    first = _entry(
        session_key="agent:main:telegram:dm:chat-a:user",
        soul_project_key="hermes-agent",
        soul_project_path="/tmp/hermes-agent",
    )
    second = _entry(
        session_key="agent:main:telegram:dm:chat-b:user",
        session_id="sess-2",
        soul_project_key="other-project",
        soul_project_path="/tmp/other-project",
    )

    assert SessionEntry.from_dict(first.to_dict()).soul_project_key == "hermes-agent"
    assert SessionEntry.from_dict(second.to_dict()).soul_project_key == "other-project"


def test_bound_project_appears_in_session_context_prompt():
    entry = _entry(
        soul_project_key="hermes-agent",
        soul_project_path="/tmp/hermes-agent",
    )
    context = build_session_context(entry.origin, GatewayConfig(), entry)  # type: ignore[arg-type]

    prompt = build_session_context_prompt(context)

    assert "**Active project:**" in prompt
    assert "- key: hermes-agent" in prompt
    assert "- path: /tmp/hermes-agent" in prompt
    assert "`-p hermes-agent`" in prompt
    assert "overrides launch cwd and gateway cwd" in prompt


def test_bound_project_sets_gateway_runtime_cwd():
    entry = _entry(
        soul_project_key="hermes-agent",
        soul_project_path="/tmp/hermes-agent",
    )
    context = build_session_context(entry.origin, GatewayConfig(), entry)  # type: ignore[arg-type]
    runner = object.__new__(GatewayRunner)
    runner._set_session_env = GatewayRunner._set_session_env.__get__(runner, GatewayRunner)

    tokens = runner._set_session_env(context)
    try:
        assert get_session_env("HERMES_SESSION_SOUL_PROJECT_KEY") == "hermes-agent"
        assert get_session_env("HERMES_SESSION_SOUL_PROJECT_PATH") == "/tmp/hermes-agent"
        from agent.runtime_cwd import resolve_context_cwd

        assert str(resolve_context_cwd()) == "/tmp/hermes-agent"
    finally:
        from gateway.session_context import clear_session_vars

        clear_session_vars(tokens)
