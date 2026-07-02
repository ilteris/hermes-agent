"""Tests for structured Soul CLI tools."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hermes_constants import reset_hermes_home_override, set_hermes_home_override


@pytest.fixture()
def project_env(monkeypatch, tmp_path):
    token = set_hermes_home_override(tmp_path / "hermes-home")
    root = tmp_path / "projects"
    hermes = root / "hermes-agent"
    hermes.mkdir(parents=True)
    manifest = tmp_path / "PROJECTS.json"
    manifest.write_text(
        json.dumps({"projects": {"hermes-agent": {"name": "Hermes Agent", "path": str(hermes)}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("SOUL_PROJECTS_PATH", str(manifest))
    try:
        yield {"hermes": hermes.resolve()}
    finally:
        reset_hermes_home_override(token)


def test_soul_project_resolve_returns_json(project_env):
    from tools.soul_tool import soul_project_resolve

    payload = json.loads(soul_project_resolve("hermes-agent"))

    assert payload["success"] is True
    assert payload["project"]["key"] == "hermes-agent"
    assert payload["project"]["path"] == str(project_env["hermes"])


def test_soul_work_begin_builds_argv_array(monkeypatch, project_env):
    from tools import soul_tool

    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout='{"run_id":"run-1"}', stderr="")

    monkeypatch.setattr(soul_tool.subprocess, "run", fake_run)

    payload = json.loads(
        soul_tool.soul_work_begin(
            project="hermes-agent",
            subject="Test subject",
            objective="Test objective",
            done=["passes"],
            tags=["test"],
            plan_path="plans/001.md",
        )
    )

    assert payload["success"] is True
    assert payload["parsed"] == {"run_id": "run-1"}
    argv = calls[0][0]
    assert argv[:6] == ["soul", "work", "begin", "-p", "hermes-agent", "--json"]
    assert "--plan" in argv
    assert "--subject" in argv
    assert calls[0][1]["cwd"] == str(project_env["hermes"])


def test_soul_work_missing_project_fails_clearly():
    from tools.soul_tool import soul_work_begin

    payload = json.loads(soul_work_begin(project=""))

    assert payload["success"] is False
    assert "project is required" in payload["error"]


def test_soul_toolset_is_registered():
    from toolsets import TOOLSETS
    import tools.soul_tool  # noqa: F401
    from tools.registry import registry

    assert "soul" in TOOLSETS
    names = {entry.name for entry in registry._snapshot_entries() if entry.toolset == "soul"}
    assert "soul_project_resolve" in names
    assert "soul_work_begin" in names
