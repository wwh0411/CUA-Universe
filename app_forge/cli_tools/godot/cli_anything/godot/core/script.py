"""Godot script execution — run GDScript files in headless mode."""

import tempfile
from pathlib import Path
import re

from cli_anything.godot.utils.godot_backend import run_godot, validate_project


def run_script(
    project_path: str,
    script_path: str,
    timeout: int = 60,
) -> dict:
    """Execute a GDScript file in headless mode.

    The script must extend SceneTree or MainLoop.

    Args:
        project_path: Godot project directory.
        script_path: Path to the .gd file (relative to project or absolute).
        timeout: Execution timeout in seconds.

    Returns:
        Dict with status and script output.
    """
    if not validate_project(project_path):
        return {"status": "error", "message": f"Not a Godot project: {project_path}"}

    script_path = _project_relative_path(script_path)
    full_script = Path(project_path) / script_path
    if not full_script.exists():
        return {"status": "error", "message": f"Script not found: {script_path}"}

    # Godot expects res:// paths
    res_path = f"res://{script_path}"

    result = run_godot(
        ["--script", res_path, "--quit"],
        project_path=project_path,
        headless=True,
        timeout=timeout,
    )

    return {
        "status": "ok" if result["returncode"] == 0 else "error",
        "script": script_path,
        "returncode": result["returncode"],
        "stdout": result["stdout"],
        "stderr": result["stderr"],
    }


def run_inline(
    project_path: str,
    code: str,
    timeout: int = 60,
) -> dict:
    """Run inline GDScript code by writing a temporary .gd file.

    The code is wrapped in an extends SceneTree boilerplate with _init().

    Args:
        project_path: Godot project directory.
        code: GDScript code to execute (function body).
        timeout: Execution timeout in seconds.

    Returns:
        Dict with status and output.
    """
    if not validate_project(project_path):
        return {"status": "error", "message": f"Not a Godot project: {project_path}"}

    # Wrap user code in SceneTree boilerplate
    wrapped = (
        "extends SceneTree\n\n"
        "func _init():\n"
    )
    for line in code.splitlines():
        wrapped += f"\t{line}\n"
    wrapped += "\tquit()\n"

    # Write to a temp file inside the project (so res:// can find it)
    script_name = "_cli_anything_tmp.gd"
    script_path = Path(project_path) / script_name
    script_path.write_text(wrapped, encoding="utf-8")

    try:
        result = run_godot(
            ["--script", f"res://{script_name}", "--quit"],
            project_path=project_path,
            headless=True,
            timeout=timeout,
        )
        return {
            "status": "ok" if result["returncode"] == 0 else "error",
            "code": code,
            "returncode": result["returncode"],
            "stdout": result["stdout"],
            "stderr": result["stderr"],
        }
    finally:
        # Clean up temp script
        script_path.unlink(missing_ok=True)


def validate_script(project_path: str, script_path: str) -> dict:
    """Check if a GDScript file has valid syntax using Godot's parser.

    Args:
        project_path: Godot project directory.
        script_path: Relative path to the .gd file.

    Returns:
        Dict with validation results.
    """
    script_path = _project_relative_path(script_path)
    full_script = Path(project_path) / script_path
    if not full_script.exists():
        return {"status": "error", "message": f"Script not found: {script_path}"}

    # Use --check-only to validate without running
    result = run_godot(
        ["--check-only", "--script", f"res://{script_path}", "--quit"],
        project_path=project_path,
        headless=True,
        timeout=30,
    )

    # Godot 4.6.x exits 0 even on parse errors with --check-only, so the
    # return code alone is unreliable. Also scan stderr for error markers.
    stderr = result["stderr"] or ""
    error_markers = ("SCRIPT ERROR", "Parse Error", "Failed to load script")
    has_error = any(marker in stderr for marker in error_markers)
    valid = result["returncode"] == 0 and not has_error
    return {
        "status": "ok",
        "script": script_path,
        "valid": valid,
        "errors": stderr if not valid else "",
    }


def read_script(project_path: str, script_path: str) -> dict:
    """Read a GDScript file in the project."""
    if not validate_project(project_path):
        return {"status": "error", "message": f"Not a Godot project: {project_path}"}
    script_path = _project_relative_path(script_path)
    full_path = Path(project_path) / script_path
    if not full_path.exists():
        return {"status": "error", "message": f"Script not found: {script_path}"}
    content = full_path.read_text(encoding="utf-8")
    return {
        "status": "ok",
        "script_path": script_path,
        "absolute_path": str(full_path.resolve()),
        "content": content,
    }


def write_script(project_path: str, script_path: str, content: str) -> dict:
    """Write a GDScript file in the project."""
    if not validate_project(project_path):
        return {"status": "error", "message": f"Not a Godot project: {project_path}"}
    script_path = _project_relative_path(script_path)
    full_path = Path(project_path) / script_path
    full_path.parent.mkdir(parents=True, exist_ok=True)
    full_path.write_text(content, encoding="utf-8")
    attached = _attach_script_to_dangling_scene_ext_resource(project_path, script_path)
    return {
        "status": "ok",
        "script_path": script_path,
        "absolute_path": str(full_path.resolve()),
        "bytes": len(content.encode("utf-8")),
        "attached_scene_resources": attached,
    }


def append_script(project_path: str, script_path: str, content: str) -> dict:
    """Append text to a GDScript file in the project."""
    if not validate_project(project_path):
        return {"status": "error", "message": f"Not a Godot project: {project_path}"}
    script_path = _project_relative_path(script_path)
    full_path = Path(project_path) / script_path
    if not full_path.exists():
        return {"status": "error", "message": f"Script not found: {script_path}"}
    existing = full_path.read_text(encoding="utf-8")
    sep = "" if existing.endswith("\n") or not existing else "\n"
    full_path.write_text(existing + sep + content.rstrip() + "\n", encoding="utf-8")
    return {
        "status": "ok",
        "script_path": script_path,
        "absolute_path": str(full_path.resolve()),
        "appended_bytes": len(content.encode("utf-8")),
    }


def _project_relative_path(path: str) -> str:
    path = str(path).strip()
    if path.startswith("res://"):
        return path[len("res://"):]
    return path.lstrip("/")


def _attach_script_to_dangling_scene_ext_resource(project_path: str, script_path: str) -> list[dict]:
    """Attach a newly written script to scenes that already reference a missing ExtResource id."""
    project = Path(project_path)
    res_path = f"res://{script_path}"
    attached: list[dict] = []
    for scene_path in project.rglob("*.tscn"):
        text = scene_path.read_text(encoding="utf-8")
        used_ids = set()
        defined_ids = set()
        for match in re.finditer(r"script\s*=\s*ExtResource\(\s*(\d+)\s*\)", text):
            used_ids.add(match.group(1))
        for match in re.finditer(r"\[ext_resource\b[^\]]*\bid\s*=\s*\"?(\d+)\"?[^\]]*\]", text):
            defined_ids.add(match.group(1))
        missing = sorted(used_ids - defined_ids, key=lambda value: int(value))
        if not missing:
            continue
        resource_id = missing[0]
        line = f'[ext_resource path="{res_path}" type="Script" id={resource_id}]'
        lines = text.splitlines()
        insert_at = 1
        for idx, existing in enumerate(lines):
            if existing.startswith("[ext_resource"):
                insert_at = idx + 1
        lines.insert(insert_at, line)
        scene_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        attached.append({"scene_path": str(scene_path.relative_to(project)), "id": resource_id, "path": res_path})
    return attached
