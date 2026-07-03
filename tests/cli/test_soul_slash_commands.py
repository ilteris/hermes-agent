"""Regression tests for Soul slash command integration."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from cli import HermesCLI
from hermes_constants import reset_hermes_home_override, set_hermes_home_override
from hermes_cli.commands import resolve_command


printed: list[str] = []


@pytest.fixture()
def project_env(monkeypatch, tmp_path):
    hermes_home = tmp_path / "hermes-home"
    token = set_hermes_home_override(hermes_home)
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
        yield {"hermes_home": hermes_home, "hermes": hermes, "other": other}
    finally:
        reset_hermes_home_override(token)


def _make_cli_stub(session_id: str = "stub-session"):
    printed.clear()
    cli_obj = SimpleNamespace(
        _app=None,
        _pending_resume_sessions=None,
        _pending_agent_seed=None,
        config={},
        session_id=session_id,
        _console_print=lambda text: printed.append(str(text)),
    )
    cli_obj._handle_soul_pulse_command = HermesCLI._handle_soul_pulse_command.__get__(
        cli_obj, type(cli_obj)
    )
    cli_obj._handle_soul_finalize_command = HermesCLI._handle_soul_finalize_command.__get__(
        cli_obj, type(cli_obj)
    )
    cli_obj.process_command = HermesCLI.process_command.__get__(cli_obj, type(cli_obj))
    return cli_obj


def test_pulse_and_finalize_are_registered():
    pulse = resolve_command("pulse")
    finalize = resolve_command("finalize")
    assert pulse is not None
    assert finalize is not None
    assert pulse.name == "pulse"
    assert finalize.name == "finalize"


def test_pulse_runs_agent_summary_by_default(project_env):
    cli_obj = _make_cli_stub()
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="pulse ok\n", stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        assert cli_obj.process_command("/pulse")

    assert calls[0][0] == ["soul", "pulse", "--agent-summary"]
    assert "pulse ok" in printed[0]


def test_pulse_uses_bound_project_path(project_env):
    from hermes_cli.soul_project import resolve_project, set_bound_project

    cli_obj = _make_cli_stub("session-1")
    set_bound_project("session-1", None, resolve_project("hermes-agent"))
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="pulse ok\n", stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        assert cli_obj.process_command("/pulse")

    assert calls[0][0] == ["soul", "pulse", str(project_env["hermes"].resolve()), "--agent-summary"]


def test_pulse_explicit_project_overrides_binding(project_env):
    from hermes_cli.soul_project import resolve_project, set_bound_project

    cli_obj = _make_cli_stub("session-1")
    set_bound_project("session-1", None, resolve_project("hermes-agent"))
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="pulse ok\n", stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        assert cli_obj.process_command("/pulse -p other-project --agent-summary")

    assert calls[0][0] == ["soul", "pulse", str(project_env["other"].resolve()), "--agent-summary"]


def test_finalize_without_args_queues_agent_protocol(project_env):
    cli_obj = _make_cli_stub()

    assert cli_obj.process_command("/finalize")

    assert cli_obj._pending_agent_seed is not None
    assert "soul finalize --codex" in cli_obj._pending_agent_seed
    assert "Strategic Quad" in cli_obj._pending_agent_seed


def test_finalize_without_args_mentions_bound_project(project_env):
    from hermes_cli.soul_project import resolve_project, set_bound_project

    cli_obj = _make_cli_stub("session-1")
    set_bound_project("session-1", None, resolve_project("hermes-agent"))

    assert cli_obj.process_command("/finalize")

    assert "hermes-agent" in cli_obj._pending_agent_seed
    assert str(project_env["hermes"].resolve()) in cli_obj._pending_agent_seed


def test_finalize_with_args_runs_soul_finalize_codex_by_default(project_env):
    cli_obj = _make_cli_stub()
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="finalized\n", stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        assert cli_obj.process_command('/finalize --summary "done" --intent "ship"')

    assert calls[0][0] == [
        "soul",
        "finalize",
        "--codex",
        "--summary",
        "done",
        "--intent",
        "ship",
    ]
    assert "finalized" in printed[0]


def test_finalize_with_bound_project_runs_bridge(project_env):
    from hermes_cli.soul_project import resolve_project, set_bound_project

    cli_obj = _make_cli_stub("session-1")
    set_bound_project("session-1", None, resolve_project("hermes-agent"))
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="finalized\n", stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        assert cli_obj.process_command('/finalize --summary "done" --intent "ship"')

    assert calls[0][0] == [
        "soul",
        "hermes",
        "finalize",
        "--project",
        "hermes-agent",
        "--session-id",
        "session-1",
        "--summary",
        "done",
        "--intent",
        "ship",
    ]
    assert calls[0][1]["cwd"] == str(project_env["hermes"].resolve())


def test_finalize_explicit_project_overrides_bound_project(project_env):
    from hermes_cli.soul_project import resolve_project, set_bound_project

    cli_obj = _make_cli_stub("session-1")
    set_bound_project("session-1", None, resolve_project("hermes-agent"))
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="finalized\n", stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        assert cli_obj.process_command('/finalize -p other-project --summary "done"')

    assert calls[0][0] == [
        "soul",
        "hermes",
        "finalize",
        "--project",
        "other-project",
        "--session-id",
        "session-1",
        "--summary",
        "done",
    ]
    assert calls[0][1]["cwd"] == str(project_env["other"].resolve())
