"""Tests for the Hermes /project CLI command."""

from __future__ import annotations

import json
from pathlib import Path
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
        _console_print=lambda text: printed.append(str(text)),
        session_id=session_id,
    )
    cli_obj._handle_project_command = HermesCLI._handle_project_command.__get__(
        cli_obj, type(cli_obj)
    )
    cli_obj.process_command = HermesCLI.process_command.__get__(cli_obj, type(cli_obj))
    return cli_obj


def test_project_command_is_registered_with_alias():
    command = resolve_command("project")
    alias = resolve_command("p")

    assert command is not None
    assert command.name == "project"
    assert alias is not None
    assert alias.name == "project"


def test_project_list_outputs_projects(project_env):
    cli_obj = _make_cli_stub()

    assert cli_obj.process_command("/project list")

    output = "\n".join(printed)
    assert "hermes-agent" in output
    assert "other-project" in output


def test_project_key_binds_current_session(project_env):
    from hermes_cli.soul_project import get_bound_project

    cli_obj = _make_cli_stub("session-1")

    assert cli_obj.process_command("/project hermes-agent")

    bound = get_bound_project("session-1", None)
    assert bound is not None
    assert bound.key == "hermes-agent"
    assert "Bound project: hermes-agent" in "\n".join(printed)


def test_project_clear_clears_current_session_only(project_env):
    from hermes_cli.soul_project import get_bound_project, resolve_project, set_bound_project

    set_bound_project("session-1", None, resolve_project("hermes-agent"))
    set_bound_project("session-2", None, resolve_project("other-project"))
    cli_obj = _make_cli_stub("session-1")

    assert cli_obj.process_command("/project clear")

    assert get_bound_project("session-1", None) is None
    assert get_bound_project("session-2", None).key == "other-project"  # type: ignore[union-attr]


def test_project_show_includes_explicit_binding(project_env):
    from hermes_cli.soul_project import resolve_project, set_bound_project

    set_bound_project("session-1", None, resolve_project("hermes-agent"))
    cli_obj = _make_cli_stub("session-1")

    assert cli_obj.process_command("/project")

    output = "\n".join(printed)
    assert "Active project: hermes-agent" in output
    assert str(project_env["hermes"].resolve()) in output


def test_project_bind_updates_session_cwd_when_available(project_env):
    cli_obj = _make_cli_stub("session-1")

    with patch("agent.runtime_cwd.set_session_cwd") as set_cwd:
        assert cli_obj.process_command("/project hermes-agent")

    set_cwd.assert_called_once_with(str(project_env["hermes"].resolve()))
