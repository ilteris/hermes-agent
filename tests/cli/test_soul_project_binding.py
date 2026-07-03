"""Tests for Soul project binding helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hermes_constants import reset_hermes_home_override, set_hermes_home_override


@pytest.fixture()
def soul_projects(monkeypatch, tmp_path):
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
                    "hermes-agent": {
                        "name": "Hermes Agent",
                        "path": str(hermes),
                    },
                    "other-project": {
                        "name": "Other Project",
                        "path": str(other),
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("SOUL_PROJECTS_PATH", str(manifest))
    return {"root": root, "hermes": hermes, "other": other, "manifest": manifest}


@pytest.fixture()
def hermes_home(tmp_path):
    token = set_hermes_home_override(tmp_path / "hermes-home")
    try:
        yield tmp_path / "hermes-home"
    finally:
        reset_hermes_home_override(token)


def test_known_key_resolves_to_project(soul_projects):
    from hermes_cli.soul_project import resolve_project

    project = resolve_project("hermes-agent")

    assert project.key == "hermes-agent"
    assert project.name == "Hermes Agent"
    assert project.path == str(soul_projects["hermes"].resolve())
    assert project.source == "explicit-key"


def test_resolve_project_prefers_project_binding_contract(monkeypatch, tmp_path):
    from hermes_cli import soul_project

    root = tmp_path / "repo"
    root.mkdir()

    def fake_binding(selector: str, *, by_path: bool):
        assert selector == "demo"
        assert by_path is False
        return {
            "schema_version": "project-binding/v1",
            "project_key": "demo",
            "name": "Demo",
            "declared_path": "~/demo",
            "resolved_path": str(root),
            "resolution": "tilde_home",
            "exists": True,
            "portable": True,
            "suggested_path": None,
            "companion_paths": [],
            "source": {"manifest": "~/soul-cli/soul/config/PROJECTS.json"},
        }

    monkeypatch.setattr(soul_project, "_run_binding_command", fake_binding)
    monkeypatch.setattr(
        soul_project,
        "_load_projects_manifest",
        lambda: (_ for _ in ()).throw(AssertionError("manifest fallback should not run")),
    )

    project = soul_project.resolve_project("demo")

    assert project.key == "demo"
    assert project.path == str(root.resolve())
    assert project.declared_path == "~/demo"
    assert project.resolution == "tilde_home"
    assert project.portable is True
    assert project.schema_version == "project-binding/v1"
    assert project.manifest == "~/soul-cli/soul/config/PROJECTS.json"


def test_path_resolution_prefers_project_binding_contract(monkeypatch, tmp_path):
    from hermes_cli import soul_project

    root = tmp_path / "repo"
    nested = root / "pkg" / "module.py"
    nested.parent.mkdir(parents=True)
    nested.write_text("", encoding="utf-8")
    calls = []

    def fake_binding(selector: str, *, by_path: bool):
        calls.append((selector, by_path))
        if not by_path:
            return None
        return {
            "schema_version": "project-binding/v1",
            "project_key": "demo",
            "name": "Demo",
            "declared_path": "~/demo",
            "resolved_path": str(root),
            "resolution": "tilde_home",
            "exists": True,
            "portable": True,
            "suggested_path": None,
            "companion_paths": [],
            "source": {"manifest": "~/soul-cli/soul/config/PROJECTS.json"},
        }

    monkeypatch.setattr(soul_project, "_run_binding_command", fake_binding)
    monkeypatch.setattr(
        soul_project,
        "_load_projects_manifest",
        lambda: (_ for _ in ()).throw(AssertionError("manifest fallback should not run")),
    )

    project = soul_project.resolve_project(str(nested))

    assert project.key == "demo"
    assert project.source == "explicit-path"
    assert calls == [(str(nested), False), (str(nested.resolve(strict=False)), True)]


def test_path_inside_known_project_resolves_to_project(soul_projects):
    from hermes_cli.soul_project import resolve_project

    nested = soul_projects["hermes"] / "hermes_cli" / "commands.py"
    project = resolve_project(str(nested))

    assert project.key == "hermes-agent"
    assert project.path == str(soul_projects["hermes"].resolve())
    assert project.source == "explicit-path"


def test_unknown_project_raises_clear_error(soul_projects):
    from hermes_cli.soul_project import SoulProjectError, resolve_project

    with pytest.raises(SoulProjectError, match="Unknown Soul project"):
        resolve_project("missing-project")


def test_list_projects_returns_sorted_projects(soul_projects):
    from hermes_cli.soul_project import list_projects

    projects = list_projects()

    assert [project.key for project in projects] == ["hermes-agent", "other-project"]


def test_binding_is_isolated_by_session_identity(soul_projects, hermes_home):
    from hermes_cli.soul_project import get_bound_project, resolve_project, set_bound_project

    hermes = resolve_project("hermes-agent")
    other = resolve_project("other-project")

    set_bound_project("session-a", None, hermes)
    set_bound_project("session-b", None, other)

    assert get_bound_project("session-a", None) == hermes
    assert get_bound_project("session-b", None) == other
    assert get_bound_project("session-c", None) is None


def test_binding_can_use_gateway_session_key(soul_projects, hermes_home):
    from hermes_cli.soul_project import get_bound_project, resolve_project, set_bound_project

    hermes = resolve_project("hermes-agent")

    set_bound_project(None, "telegram:chat:topic", hermes)

    assert get_bound_project(None, "telegram:chat:topic") == hermes
    assert get_bound_project(None, "telegram:other:topic") is None


def test_clear_binding_removes_only_matching_session(soul_projects, hermes_home):
    from hermes_cli.soul_project import (
        clear_bound_project,
        get_bound_project,
        resolve_project,
        set_bound_project,
    )

    hermes = resolve_project("hermes-agent")
    other = resolve_project("other-project")
    set_bound_project("session-a", None, hermes)
    set_bound_project("session-b", None, other)

    clear_bound_project("session-a", None)

    assert get_bound_project("session-a", None) is None
    assert get_bound_project("session-b", None) == other


def test_project_args_uses_project_key(soul_projects):
    from hermes_cli.soul_project import project_args, resolve_project

    assert project_args(None) == []
    assert project_args(resolve_project("hermes-agent")) == ["-p", "hermes-agent"]
