"""Gateway slash-command tests for Soul project grounding."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from gateway.config import GatewayConfig, Platform
from gateway.platforms.base import MessageEvent, MessageType
from gateway.run import GatewayRunner
from gateway.session import SessionSource, SessionStore
from hermes_constants import reset_hermes_home_override, set_hermes_home_override
from hermes_cli.commands import is_gateway_known_command, resolve_command


@pytest.fixture()
def project_env(monkeypatch, tmp_path):
    token = set_hermes_home_override(tmp_path / "hermes-home")
    root = tmp_path / "projects"
    hermes = root / "hermes-agent"
    other = root / "other-project"
    hermes.mkdir(parents=True)
    other.mkdir(parents=True)
    manifest = tmp_path / "PROJECTS.json"
    manifest.write_text(
        json.dumps(
            {
                "projects": {
                    "hermes-agent": {"name": "Hermes Agent", "path": str(hermes)},
                    "other-project": {"name": "Other Project", "path": str(other)},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("SOUL_PROJECTS_PATH", str(manifest))
    try:
        yield {"hermes": hermes.resolve(), "other": other.resolve()}
    finally:
        reset_hermes_home_override(token)


@pytest.fixture()
def runner(tmp_path):
    obj = object.__new__(GatewayRunner)
    obj.config = GatewayConfig()
    obj.session_store = SessionStore(tmp_path / "sessions", obj.config)
    obj._session_key_for_source = GatewayRunner._session_key_for_source.__get__(obj, GatewayRunner)
    obj._handle_project_command = GatewayRunner._handle_project_command.__get__(obj, GatewayRunner)
    obj._handle_pulse_command = GatewayRunner._handle_pulse_command.__get__(obj, GatewayRunner)
    obj._handle_finalize_command = GatewayRunner._handle_finalize_command.__get__(obj, GatewayRunner)
    obj._get_gateway_session_entry = GatewayRunner._get_gateway_session_entry.__get__(obj, GatewayRunner)
    obj._save_gateway_session_store = GatewayRunner._save_gateway_session_store.__get__(obj, GatewayRunner)
    obj._extract_project_override = GatewayRunner._extract_project_override.__get__(obj, GatewayRunner)
    return obj


def _event(text: str) -> MessageEvent:
    return MessageEvent(
        text=text,
        message_type=MessageType.TEXT,
        source=SessionSource(platform=Platform.TELEGRAM, chat_id="chat", user_id="user"),
        message_id="msg-1",
    )


def test_gateway_knows_project_pulse_finalize_commands():
    assert resolve_command("project").name == "project"  # type: ignore[union-attr]
    assert is_gateway_known_command("project")
    assert is_gateway_known_command("pulse")
    assert is_gateway_known_command("finalize")


@pytest.mark.asyncio
async def test_gateway_project_binds_current_session(runner, project_env):
    result = await runner._handle_project_command(_event("/project hermes-agent"))

    entry = runner.session_store.get_or_create_session(_event("x").source)
    assert "Bound project: hermes-agent" in result
    assert entry.soul_project_key == "hermes-agent"
    assert entry.soul_project_path == str(project_env["hermes"])


@pytest.mark.asyncio
async def test_gateway_pulse_uses_bound_project(runner, project_env):
    await runner._handle_project_command(_event("/project hermes-agent"))
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="pulse ok\n", stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        result = await runner._handle_pulse_command(_event("/pulse"))

    assert "pulse ok" in result
    assert calls[0][0] == ["soul", "pulse", str(project_env["hermes"]), "--agent-summary"]
    assert calls[0][1]["cwd"] == str(project_env["hermes"])


@pytest.mark.asyncio
async def test_gateway_pulse_explicit_project_overrides_binding(runner, project_env):
    await runner._handle_project_command(_event("/project hermes-agent"))
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="pulse ok\n", stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        await runner._handle_pulse_command(_event("/pulse -p other-project"))

    assert calls[0][0] == ["soul", "pulse", str(project_env["other"]), "--agent-summary"]


@pytest.mark.asyncio
async def test_gateway_finalize_requires_project(runner, project_env):
    result = await runner._handle_finalize_command(_event('/finalize --summary "done"'))

    assert "Bind a project first" in result


@pytest.mark.asyncio
async def test_gateway_finalize_uses_bridge_with_bound_project(runner, project_env):
    await runner._handle_project_command(_event("/project hermes-agent"))
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="finalized\n", stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        result = await runner._handle_finalize_command(
            _event('/finalize --summary "done" --intent "ship"')
        )

    assert "finalized" in result
    assert calls[0][0] == [
        "soul",
        "hermes",
        "finalize",
        "--project",
        "hermes-agent",
        "--session-id",
        runner.session_store.get_or_create_session(_event("/noop").source).session_id,
        "--summary",
        "done",
        "--intent",
        "ship",
    ]
    assert calls[0][1]["cwd"] == str(project_env["hermes"])
