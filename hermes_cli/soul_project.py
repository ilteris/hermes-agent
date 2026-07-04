"""Soul project resolution and per-session binding helpers.

Hermes keeps UX/session state here, while soul-cli remains the authority for
project lifecycle commands. Project resolution prefers the shared soul-cli
``project-binding/v1`` contract and falls back to the local manifest parser only
when an older or unavailable soul CLI cannot provide that contract.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from subprocess import DEVNULL, PIPE, TimeoutExpired, run as _subprocess_run
from typing import Any

from hermes_constants import get_hermes_home
from utils import atomic_replace


_PROJECTS_ENV = "SOUL_PROJECTS_PATH"
_BINDINGS_FILENAME = "soul_project_bindings.json"
_BINDINGS_FILE_MODE = 0o600
_BINDING_SCHEMA_VERSION = "project-binding/v1"
_SOUL_BINDING_TIMEOUT_SEC = 10
_ACTIVE_PROJECT_STATUS = "active"


class SoulProjectError(ValueError):
    """Raised when a Soul project cannot be resolved or stored."""


@dataclass(frozen=True)
class SoulProject:
    key: str
    name: str
    path: str
    source: str  # explicit-key | explicit-path | cwd | none
    declared_path: str | None = None
    resolution: str | None = None
    exists: bool | None = None
    portable: bool | None = None
    suggested_path: str | None = None
    schema_version: str | None = None
    manifest: str | None = None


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
        declared_path=raw_path,
        manifest=str(_projects_manifest_path()),
    )


def _run_binding_command(selector: str, *, by_path: bool) -> dict[str, Any] | None:
    """Return soul-cli's project-binding/v1 payload, or None if unavailable.

    Unavailability intentionally includes older soul CLI versions, missing soul
    binaries, non-zero exits, and malformed JSON so Hermes can keep working with
    the legacy manifest parser during rollouts.
    """

    argv = ["soul", "project", "binding"]
    if by_path:
        argv.extend(["--path", selector])
    else:
        argv.append(selector)
    argv.append("--json")

    try:
        result = _subprocess_run(
            argv,
            stdin=DEVNULL,
            stdout=PIPE,
            stderr=PIPE,
            text=True,
            timeout=_SOUL_BINDING_TIMEOUT_SEC,
        )
    except (FileNotFoundError, TimeoutExpired, OSError):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _project_from_binding_payload(payload: dict[str, Any], *, source: str) -> SoulProject | None:
    if payload.get("schema_version") != _BINDING_SCHEMA_VERSION:
        return None
    key = payload.get("project_key")
    resolved_path = payload.get("resolved_path")
    if not isinstance(key, str) or not key.strip():
        return None
    if not isinstance(resolved_path, str) or not resolved_path.strip():
        return None
    name = payload.get("name")
    source_payload = payload.get("source")
    manifest = None
    if isinstance(source_payload, dict) and isinstance(source_payload.get("manifest"), str):
        manifest = source_payload["manifest"]
    return SoulProject(
        key=key,
        name=name if isinstance(name, str) and name.strip() else key,
        path=str(_expand_path(resolved_path)),
        source=source,
        declared_path=payload.get("declared_path") if isinstance(payload.get("declared_path"), str) else None,
        resolution=payload.get("resolution") if isinstance(payload.get("resolution"), str) else None,
        exists=payload.get("exists") if isinstance(payload.get("exists"), bool) else None,
        portable=payload.get("portable") if isinstance(payload.get("portable"), bool) else None,
        suggested_path=payload.get("suggested_path") if isinstance(payload.get("suggested_path"), str) else None,
        schema_version=_BINDING_SCHEMA_VERSION,
        manifest=manifest,
    )


def _resolve_with_binding_contract(value: str, *, by_path: bool, source: str) -> SoulProject | None:
    # A SOUL_PROJECTS_PATH override is an explicit local/test manifest override.
    # Keep honoring it through the in-process fallback parser because older soul
    # binaries may not forward that override consistently through every project
    # subcommand.
    if os.getenv(_PROJECTS_ENV, "").strip():
        return None
    payload = _run_binding_command(value, by_path=by_path)
    if payload is None:
        return None
    return _project_from_binding_payload(payload, source=source)


def list_projects(*, include_inactive: bool = False) -> list[SoulProject]:
    """Return known Soul projects sorted by key.

    Listing remains manifest-backed because ``soul project binding`` resolves one
    key/path at a time. Per-project resolution still uses the shared binding
    contract when available.
    """

    projects: list[SoulProject] = []
    for key, raw in sorted(_load_projects_manifest().items()):
        if not include_inactive and isinstance(raw, dict):
            status = str(raw.get("status") or _ACTIVE_PROJECT_STATUS)
            if status != _ACTIVE_PROJECT_STATUS:
                continue
        project = _project_from_manifest(str(key), raw, source="none")
        if project is not None:
            projects.append(project)
    return projects


def resolve_project(project_or_path: str) -> SoulProject:
    """Resolve a Soul project key or a filesystem path inside a known project."""
    value = (project_or_path or "").strip()
    if not value:
        raise SoulProjectError("Soul project key or path is required.")

    contract_project = _resolve_with_binding_contract(value, by_path=False, source="explicit-key")
    if contract_project is not None:
        return contract_project

    candidate = _expand_path(value)
    contract_project = _resolve_with_binding_contract(str(candidate), by_path=True, source="explicit-path")
    if contract_project is not None:
        return contract_project

    manifest = _load_projects_manifest()
    if value in manifest:
        project = _project_from_manifest(value, manifest[value], source="explicit-key")
        if project is None:
            raise SoulProjectError(f"Soul project {value!r} does not define a usable path.")
        return project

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
            declared_path=str(raw["declared_path"]) if raw.get("declared_path") is not None else None,
            resolution=str(raw["resolution"]) if raw.get("resolution") is not None else None,
            exists=raw.get("exists") if isinstance(raw.get("exists"), bool) else None,
            portable=raw.get("portable") if isinstance(raw.get("portable"), bool) else None,
            suggested_path=str(raw["suggested_path"]) if raw.get("suggested_path") is not None else None,
            schema_version=str(raw["schema_version"]) if raw.get("schema_version") is not None else None,
            manifest=str(raw["manifest"]) if raw.get("manifest") is not None else None,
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
