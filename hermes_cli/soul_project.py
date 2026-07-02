"""Soul project resolution and per-session binding helpers.

Hermes keeps UX/session state here, while soul-cli remains the authority for
project lifecycle commands.  This module intentionally reads only the project
manifest contract needed to resolve keys/paths and stores Hermes' session-scoped
binding under the active Hermes profile home.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from hermes_constants import get_hermes_home
from utils import atomic_replace


_PROJECTS_ENV = "SOUL_PROJECTS_PATH"
_BINDINGS_FILENAME = "soul_project_bindings.json"
_BINDINGS_FILE_MODE = 0o600


class SoulProjectError(ValueError):
    """Raised when a Soul project cannot be resolved or stored."""


@dataclass(frozen=True)
class SoulProject:
    key: str
    name: str
    path: str
    source: str  # explicit-key | explicit-path | cwd | none


def _expand_path(value: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(value))).resolve(strict=False)


def _projects_manifest_path() -> Path:
    override = os.getenv(_PROJECTS_ENV, "").strip()
    if override:
        return _expand_path(override)
    return Path.home() / "soul-cli" / "soul" / "config" / "PROJECTS.json"


def _load_projects_manifest() -> dict[str, Any]:
    path = _projects_manifest_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SoulProjectError(f"Soul PROJECTS.json not found at {path}") from exc
    except json.JSONDecodeError as exc:
        raise SoulProjectError(f"Soul PROJECTS.json is not valid JSON: {path}") from exc
    if not isinstance(data, dict):
        raise SoulProjectError(f"Soul PROJECTS.json must contain an object: {path}")
    projects = data.get("projects", data)
    if not isinstance(projects, dict):
        raise SoulProjectError(f"Soul PROJECTS.json projects field must contain an object: {path}")
    return projects


def _project_from_manifest(key: str, raw: Any, *, source: str) -> SoulProject | None:
    if not isinstance(raw, dict):
        return None
    raw_path = raw.get("path") or raw.get("root") or raw.get("cwd")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    raw_name = raw.get("name")
    name = raw_name if isinstance(raw_name, str) else key
    return SoulProject(
        key=key,
        name=name,
        path=str(_expand_path(raw_path)),
        source=source,
    )


def list_projects() -> list[SoulProject]:
    """Return known Soul projects sorted by key."""
    projects: list[SoulProject] = []
    for key, raw in sorted(_load_projects_manifest().items()):
        project = _project_from_manifest(str(key), raw, source="none")
        if project is not None:
            projects.append(project)
    return projects


def resolve_project(project_or_path: str) -> SoulProject:
    """Resolve a Soul project key or a filesystem path inside a known project."""
    value = (project_or_path or "").strip()
    if not value:
        raise SoulProjectError("Soul project key or path is required.")

    manifest = _load_projects_manifest()
    if value in manifest:
        project = _project_from_manifest(value, manifest[value], source="explicit-key")
        if project is None:
            raise SoulProjectError(f"Soul project {value!r} does not define a usable path.")
        return project

    candidate = _expand_path(value)
    matches: list[SoulProject] = []
    for key, raw in manifest.items():
        project = _project_from_manifest(str(key), raw, source="explicit-path")
        if project is None:
            continue
        project_root = Path(project.path).resolve(strict=False)
        try:
            candidate.relative_to(project_root)
        except ValueError:
            continue
        matches.append(project)

    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        matches.sort(key=lambda item: len(Path(item.path).parts), reverse=True)
        return matches[0]

    raise SoulProjectError(f"Unknown Soul project or project path: {project_or_path}")


def _bindings_path() -> Path:
    return get_hermes_home() / _BINDINGS_FILENAME


def _binding_identity(session_id: str | None, session_key: str | None) -> str:
    if session_id:
        return f"session:{session_id}"
    if session_key:
        return f"key:{session_key}"
    raise SoulProjectError("A session_id or session_key is required for project binding.")


def _load_bindings() -> dict[str, dict[str, Any]]:
    path = _bindings_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    bindings = data.get("bindings", data)
    return bindings if isinstance(bindings, dict) else {}


def _save_bindings(bindings: dict[str, dict[str, Any]]) -> None:
    path = _bindings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
        text=True,
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"bindings": bindings}, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, _BINDINGS_FILE_MODE)
        atomic_replace(tmp_path, path)
        os.chmod(path, _BINDINGS_FILE_MODE)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def get_bound_project(session_id: str | None, session_key: str | None) -> SoulProject | None:
    """Return the project bound to a Hermes session identity, if any."""
    identity = _binding_identity(session_id, session_key)
    raw = _load_bindings().get(identity)
    if not isinstance(raw, dict):
        return None
    try:
        return SoulProject(
            key=str(raw["key"]),
            name=str(raw.get("name") or raw["key"]),
            path=str(_expand_path(str(raw["path"]))),
            source=str(raw.get("source") or "explicit-key"),
        )
    except (KeyError, TypeError, SoulProjectError):
        return None


def set_bound_project(
    session_id: str | None,
    session_key: str | None,
    project: SoulProject,
) -> None:
    """Bind a Soul project to a Hermes session identity."""
    identity = _binding_identity(session_id, session_key)
    bindings = _load_bindings()
    bindings[identity] = asdict(project)
    _save_bindings(bindings)


def clear_bound_project(session_id: str | None, session_key: str | None) -> None:
    """Clear only the project binding for a Hermes session identity."""
    identity = _binding_identity(session_id, session_key)
    bindings = _load_bindings()
    if identity in bindings:
        del bindings[identity]
        _save_bindings(bindings)


def project_args(project: SoulProject | None) -> list[str]:
    """Return soul-cli project argv for commands that accept -p/--project."""
    if project is None:
        return []
    return ["-p", project.key]
