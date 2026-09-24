"""Godot project management — create, info, list scenes, validate."""

from pathlib import Path
import re

from cli_anything.godot.utils.godot_backend import (
    run_godot, validate_project,
)


def create_project(project_path: str, project_name: str | None = None) -> dict:
    """Create a new Godot project at the given path.

    Args:
        project_path: Directory to create the project in.
        project_name: Display name; defaults to directory name.

    Returns:
        Dict with status and project path.
    """
    path = Path(project_path)
    path.mkdir(parents=True, exist_ok=True)

    if project_name is None:
        project_name = path.name

    project_file = path / "project.godot"
    if project_file.exists():
        return {"status": "error", "message": f"Project already exists at {project_path}"}

    content = (
        '; Engine configuration file.\n'
        '; Do not edit unless you know what you are doing.\n\n'
        f'[application]\n\n'
        f'config/name="{project_name}"\n'
        f'config/features=PackedStringArray("4.4", "GL Compatibility")\n\n'
        '[rendering]\n\n'
        'renderer/rendering_method="gl_compatibility"\n'
        'renderer/rendering_method.mobile="gl_compatibility"\n'
    )

    project_file.write_text(content, encoding="utf-8")

    return {
        "status": "ok",
        "project_path": str(path.resolve()),
        "project_name": project_name,
    }


def get_project_info(project_path: str) -> dict:
    """Read project.godot and return parsed project metadata.

    Args:
        project_path: Path to Godot project directory.

    Returns:
        Dict with project name, features, settings.
    """
    if not validate_project(project_path):
        return {"status": "error", "message": f"No project.godot found at {project_path}"}

    project_file = Path(project_path) / "project.godot"
    text = project_file.read_text(encoding="utf-8")

    # Parse key=value from project.godot (INI-like format)
    info = {
        "status": "ok",
        "project_path": str(Path(project_path).resolve()),
        "name": "",
        "features": [],
        "main_scene": "",
        "sections": {},
    }

    current_section = ""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current_section = line[1:-1]
            if current_section not in info["sections"]:
                info["sections"][current_section] = {}
            continue
        if "=" in line:
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"')
            info["sections"].setdefault(current_section, {})[key] = value

            if key == "config/name":
                info["name"] = value
            elif key == "config/features":
                info["features"] = _parse_packed_string_array(value)
            elif key == "run/main_scene":
                info["main_scene"] = value

    return info


def list_scenes(project_path: str) -> dict:
    """List all .tscn and .scn scene files in the project.

    Returns:
        Dict with list of scene file paths (relative to project root).
    """
    if not validate_project(project_path):
        return {"status": "error", "message": f"No project.godot found at {project_path}"}

    root = Path(project_path)
    scenes = []
    for ext in ("*.tscn", "*.scn"):
        for f in root.rglob(ext):
            scenes.append(str(f.relative_to(root).as_posix()))

    scenes.sort()
    return {"status": "ok", "count": len(scenes), "scenes": scenes}


def list_scripts(project_path: str) -> dict:
    """List all .gd GDScript files in the project.

    Returns:
        Dict with list of script file paths.
    """
    if not validate_project(project_path):
        return {"status": "error", "message": f"No project.godot found at {project_path}"}

    root = Path(project_path)
    scripts = [
        str(f.relative_to(root).as_posix())
        for f in root.rglob("*.gd")
    ]
    scripts.sort()
    return {"status": "ok", "count": len(scripts), "scripts": scripts}


def list_resources(project_path: str) -> dict:
    """List all .tres and .res resource files in the project.

    Returns:
        Dict with list of resource file paths.
    """
    if not validate_project(project_path):
        return {"status": "error", "message": f"No project.godot found at {project_path}"}

    root = Path(project_path)
    resources = []
    for ext in ("*.tres", "*.res"):
        for f in root.rglob(ext):
            resources.append(str(f.relative_to(root).as_posix()))

    resources.sort()
    return {"status": "ok", "count": len(resources), "resources": resources}


def reimport_project(project_path: str) -> dict:
    """Force re-import of all project resources.

    Returns:
        Dict with status and Godot output.
    """
    result = run_godot(
        ["--import", "--quit"],
        project_path=project_path,
        headless=True,
        timeout=120,
    )
    return {
        "status": "ok" if result["returncode"] == 0 else "error",
        "returncode": result["returncode"],
        "stdout": result["stdout"],
        "stderr": result["stderr"],
    }


def set_project_setting(project_path: str, key: str, value: str, section: str = "application") -> dict:
    """Set or create a key in project.godot.

    Values are written as Godot project-setting literals. Plain strings are
    quoted; numbers, booleans, res:// paths, arrays, and already-quoted values
    are preserved.
    """
    if not validate_project(project_path):
        return {"status": "error", "message": f"No project.godot found at {project_path}"}

    project_file = Path(project_path) / "project.godot"
    lines = project_file.read_text(encoding="utf-8").splitlines()
    literal = _project_literal(value)
    section_header = f"[{section}]"
    current_section = None
    section_start = None
    section_end = len(lines)
    key_line = None

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if current_section == section and section_end == len(lines):
                section_end = idx
            current_section = stripped[1:-1]
            if current_section == section:
                section_start = idx
                section_end = len(lines)
            continue
        if current_section == section and stripped.startswith(f"{key}="):
            key_line = idx

    new_line = f"{key}={literal}"
    if section_start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend([section_header, "", new_line])
    elif key_line is not None:
        lines[key_line] = new_line
    else:
        insert_at = section_end
        while insert_at > section_start + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        lines.insert(insert_at, new_line)

    project_file.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return {
        "status": "ok",
        "project_path": str(Path(project_path).resolve()),
        "section": section,
        "key": key,
        "value": literal,
    }


def add_input_action(project_path: str, action: str) -> dict:
    """Add an input action entry to project.godot if missing."""
    return set_project_setting(
        project_path,
        f"{action}",
        '{"deadzone": 0.5, "events": []}',
        section="input",
    )


def add_input_key(project_path: str, action: str, key: str) -> dict:
    """Add a keyboard binding to an input action in project.godot.

    The event format targets Godot 3.x text project files, matching the overlay
    used by OSWorld.
    """
    if not validate_project(project_path):
        return {"status": "error", "message": f"No project.godot found at {project_path}"}
    project_file = Path(project_path) / "project.godot"
    text = project_file.read_text(encoding="utf-8")
    scancode = _key_to_scancode(key)
    event = (
        f'Object(InputEventKey,"resource_local_to_scene":false,'
        f'"resource_name":"","device":0,"alt":false,"shift":false,'
        f'"control":false,"meta":false,"command":false,"pressed":false,'
        f'"scancode":{scancode},"physical_scancode":0,"unicode":0,'
        f'"echo":false,"script":null)'
    )
    value = f'{{"deadzone": 0.5, "events": [ {event} ]}}'
    result = set_project_setting(project_path, action, value, section="input")
    result["key"] = key
    result["scancode"] = scancode
    result["already_present"] = event in text
    return result


def _parse_packed_string_array(value: str) -> list[str]:
    """Parse PackedStringArray('a', 'b') into a Python list."""
    value = value.strip()
    if value.startswith("PackedStringArray(") and value.endswith(")"):
        inner = value[len("PackedStringArray("):-1]
        return [s.strip().strip('"').strip("'") for s in inner.split(",") if s.strip()]
    return []


def _project_literal(value: str) -> str:
    value = str(value).strip()
    if not value:
        return '""'
    if value[0] in {'"', "'"} or value.startswith(("{", "[", "Pool", "Packed", "Object(", "Vector", "Color(")):
        return value
    if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
        return value
    if value.lower() in {"true", "false", "null"}:
        return value.lower()
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _key_to_scancode(key: str) -> int:
    name = key.strip()
    lower = name.lower()
    common = {
        "space": 32,
        "enter": 16777221,
        "return": 16777221,
        "escape": 16777217,
        "esc": 16777217,
        "tab": 16777218,
        "left": 16777231,
        "up": 16777232,
        "right": 16777233,
        "down": 16777234,
    }
    if lower in common:
        return common[lower]
    if len(name) == 1:
        return ord(name.upper())
    if lower.startswith("f") and lower[1:].isdigit():
        return 16777244 + int(lower[1:])
    raise ValueError(f"Unsupported key name: {key}")
