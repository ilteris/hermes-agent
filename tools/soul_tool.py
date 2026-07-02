"""Structured Soul CLI tools for project-bound Hermes workflows."""

from __future__ import annotations

import json
import subprocess
from typing import Any

from gateway.session_context import get_session_env
from hermes_cli.soul_project import SoulProjectError, project_args, resolve_project
from tools.registry import registry

_TOOLSET = "soul"


def _json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False)


def _redact(text: str) -> str:
    try:
        from agent.redact import redact_sensitive_text

        return redact_sensitive_text(text or "")
    except Exception:
        return text or ""


def _run(argv: list[str], *, cwd: str | None = None, timeout: int = 120) -> dict[str, Any]:
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        return {"success": False, "command": argv, "error": str(exc), "returncode": 127}
    except subprocess.TimeoutExpired as exc:
        return {"success": False, "command": argv, "error": str(exc), "returncode": None}

    stdout = _redact(result.stdout.strip())
    stderr = _redact(result.stderr.strip())
    parsed = None
    if stdout:
        try:
            parsed = json.loads(stdout)
        except json.JSONDecodeError:
            parsed = None
    return {
        "success": result.returncode == 0,
        "command": argv,
        "returncode": result.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "parsed": parsed,
    }


def _resolve(project_or_path: str) -> dict[str, Any]:
    try:
        project = resolve_project(project_or_path)
    except SoulProjectError as exc:
        return {"success": False, "error": str(exc)}
    return {"success": True, "project": project.__dict__}


def soul_project_resolve(project_or_path: str) -> str:
    return _json(_resolve(project_or_path))


def soul_project_current() -> str:
    key = get_session_env("HERMES_SESSION_SOUL_PROJECT_KEY", "")
    path = get_session_env("HERMES_SESSION_SOUL_PROJECT_PATH", "")
    if key or path:
        return _json({"success": True, "project": {"key": key, "path": path}})
    return _json({"success": False, "error": "No Soul project is bound to this session."})


def soul_project_set(project_or_path: str) -> str:
    resolved = _resolve(project_or_path)
    if not resolved.get("success"):
        return _json(resolved)
    return _json({
        "success": False,
        "error": "Use /project <key-or-path> to persist a project binding for this session.",
        "resolved": resolved.get("project"),
    })


def _require_project(project: str) -> tuple[dict[str, Any] | None, str | None, str | None]:
    if not project:
        return {"success": False, "error": "project is required"}, None, None
    resolved = _resolve(project)
    if not resolved.get("success"):
        return resolved, None, None
    info = resolved["project"]
    return None, info["key"], info["path"]


def soul_work_begin(
    project: str,
    subject: str = "",
    objective: str | None = None,
    done: list[str] | None = None,
    tags: list[str] | None = None,
    with_worktree: bool = False,
    plan_path: str | None = None,
) -> str:
    error, key, path = _require_project(project)
    if error:
        return _json(error)
    assert key is not None and path is not None
    argv = ["soul", "work", "begin", *project_args(resolve_project(key)), "--json"]
    if plan_path:
        argv.extend(["--plan", plan_path])
    if subject:
        argv.extend(["--subject", subject])
    if objective:
        argv.extend(["--description", objective])
    for item in done or []:
        argv.extend(["--done", item])
    for tag in tags or []:
        argv.extend(["--tag", tag])
    if with_worktree:
        argv.append("--with-worktree")
    return _json(_run(argv, cwd=path, timeout=180))


def soul_work_status(project: str) -> str:
    error, key, path = _require_project(project)
    if error:
        return _json(error)
    assert key is not None and path is not None
    return _json(_run(["soul", "work", "status", *project_args(resolve_project(key)), "--json"], cwd=path))


def soul_work_verify(project: str, cmd: str, run_id: str | None = None, cwd: str | None = None) -> str:
    error, key, path = _require_project(project)
    if error:
        return _json(error)
    assert key is not None and path is not None
    argv = ["soul", "work", "verify", *project_args(resolve_project(key)), "--cmd", cmd]
    if run_id:
        argv.extend(["--run-id", run_id])
    return _json(_run(argv, cwd=cwd or path, timeout=300))


def soul_work_review(project: str, task: str, run_id: str | None = None, specialist: str = "code_archaeologist") -> str:
    error, key, path = _require_project(project)
    if error:
        return _json(error)
    assert key is not None and path is not None
    argv = ["soul", "work", "review", *project_args(resolve_project(key)), "--specialist", specialist]
    if run_id:
        argv.extend(["--run-id", run_id])
    argv.append(task)
    return _json(_run(argv, cwd=path, timeout=300))


def soul_work_close(project: str, evidence: list[str] | None = None, task_id: str | None = None, run_id: str | None = None) -> str:
    error, key, path = _require_project(project)
    if error:
        return _json(error)
    assert key is not None and path is not None
    argv = ["soul", "work", "close", *project_args(resolve_project(key))]
    if task_id:
        argv.extend(["--task-id", task_id])
    if run_id:
        argv.extend(["--run-id", run_id])
    for item in evidence or []:
        argv.extend(["--evidence", item])
    return _json(_run(argv, cwd=path, timeout=180))


def _handler(fn):
    return lambda args, **_kw: fn(**args)


def _schema(name: str, description: str, properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required or [],
        },
    }


registry.register(
    name="soul_project_resolve",
    toolset=_TOOLSET,
    schema=_schema("soul_project_resolve", "Resolve a Soul project key or path.", {"project_or_path": {"type": "string"}}, ["project_or_path"]),
    handler=_handler(soul_project_resolve),
)
registry.register(
    name="soul_project_current",
    toolset=_TOOLSET,
    schema=_schema("soul_project_current", "Return the current gateway-bound Soul project, if any.", {}),
    handler=lambda _args, **_kw: soul_project_current(),
)
registry.register(
    name="soul_project_set",
    toolset=_TOOLSET,
    schema=_schema("soul_project_set", "Resolve a project and explain how to bind it with /project.", {"project_or_path": {"type": "string"}}, ["project_or_path"]),
    handler=_handler(soul_project_set),
)
registry.register(
    name="soul_work_begin",
    toolset=_TOOLSET,
    schema=_schema("soul_work_begin", "Start project-bound Soul work via soul work begin -p <project> --json.", {
        "project": {"type": "string"}, "subject": {"type": "string"}, "objective": {"type": "string"},
        "done": {"type": "array", "items": {"type": "string"}}, "tags": {"type": "array", "items": {"type": "string"}},
        "with_worktree": {"type": "boolean"}, "plan_path": {"type": "string"},
    }, ["project"]),
    handler=_handler(soul_work_begin),
)
registry.register(name="soul_work_status", toolset=_TOOLSET, schema=_schema("soul_work_status", "Show soul work status for a project.", {"project": {"type": "string"}}, ["project"]), handler=_handler(soul_work_status))
registry.register(name="soul_work_verify", toolset=_TOOLSET, schema=_schema("soul_work_verify", "Record/run a Soul work verifier command.", {"project": {"type": "string"}, "cmd": {"type": "string"}, "run_id": {"type": "string"}, "cwd": {"type": "string"}}, ["project", "cmd"]), handler=_handler(soul_work_verify))
registry.register(name="soul_work_review", toolset=_TOOLSET, schema=_schema("soul_work_review", "Request a Soul work specialist review.", {"project": {"type": "string"}, "task": {"type": "string"}, "run_id": {"type": "string"}, "specialist": {"type": "string"}}, ["project", "task"]), handler=_handler(soul_work_review))
registry.register(name="soul_work_close", toolset=_TOOLSET, schema=_schema("soul_work_close", "Close project-bound Soul work with evidence.", {"project": {"type": "string"}, "evidence": {"type": "array", "items": {"type": "string"}}, "task_id": {"type": "string"}, "run_id": {"type": "string"}}, ["project"]), handler=_handler(soul_work_close))
