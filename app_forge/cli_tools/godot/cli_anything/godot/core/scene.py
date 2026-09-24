"""Godot scene management — create, read, and modify .tscn scene files."""

from pathlib import Path
import re
from cli_anything.godot.utils.godot_backend import validate_project


def create_scene(
    project_path: str,
    scene_path: str,
    root_type: str = "Node2D",
    root_name: str | None = None,
) -> dict:
    """Create a new .tscn scene file with a root node.

    Args:
        project_path: Godot project directory.
        scene_path: Relative path for the scene (e.g. 'scenes/Main.tscn').
        root_type: Node type for root (Node2D, Node3D, Control, etc.).
        root_name: Name for the root node; defaults to filename stem.

    Returns:
        Dict with status and created file path.
    """
    if not validate_project(project_path):
        return {"status": "error", "message": f"Not a Godot project: {project_path}"}

    scene_path = _project_relative_path(scene_path)
    full_path = Path(project_path) / scene_path
    if full_path.exists():
        return {"status": "error", "message": f"Scene already exists: {scene_path}"}

    if root_name is None:
        root_name = full_path.stem

    full_path.parent.mkdir(parents=True, exist_ok=True)

    content = (
        f'[gd_scene format=3 uid="uid://{_generate_uid()}"]\n\n'
        f'[node name="{root_name}" type="{root_type}"]\n'
    )
    full_path.write_text(content, encoding="utf-8")

    return {
        "status": "ok",
        "scene_path": scene_path,
        "root_type": root_type,
        "root_name": root_name,
        "absolute_path": str(full_path.resolve()),
    }


def read_scene(project_path: str, scene_path: str) -> dict:
    """Parse a .tscn file and return its node tree structure.

    Args:
        project_path: Godot project directory.
        scene_path: Relative path to the .tscn file.

    Returns:
        Dict with scene structure (nodes, resources, connections).
    """
    scene_path = _project_relative_path(scene_path)
    full_path = Path(project_path) / scene_path
    if not full_path.exists():
        return {"status": "error", "message": f"Scene not found: {scene_path}"}

    text = full_path.read_text(encoding="utf-8")
    nodes = []
    ext_resources = []
    sub_resources = []
    connections = []

    current_section = None
    current_attrs = {}

    for line in text.splitlines():
        line = line.strip()
        if not line:
            if current_section and current_attrs:
                _store_section(current_section, current_attrs,
                               nodes, ext_resources, sub_resources, connections)
                current_section = None
                current_attrs = {}
            continue

        if line.startswith("[") and line.endswith("]"):
            if current_section and current_attrs:
                _store_section(current_section, current_attrs,
                               nodes, ext_resources, sub_resources, connections)
            tag_content = line[1:-1]
            parts = tag_content.split(None, 1)
            current_section = parts[0]
            current_attrs = _parse_tag_attrs(parts[1] if len(parts) > 1 else "")
            continue

        if "=" in line and current_section:
            key, _, value = line.partition("=")
            current_attrs[key.strip()] = value.strip()

    if current_section and current_attrs:
        _store_section(current_section, current_attrs,
                       nodes, ext_resources, sub_resources, connections)

    return {
        "status": "ok",
        "scene_path": scene_path,
        "nodes": nodes,
        "ext_resources": ext_resources,
        "sub_resources": sub_resources,
        "connections": connections,
    }


def add_node(
    project_path: str,
    scene_path: str,
    node_name: str,
    node_type: str,
    parent: str = ".",
) -> dict:
    """Append a child node to an existing .tscn scene.

    Args:
        project_path: Godot project directory.
        scene_path: Relative path to the .tscn file.
        node_name: Name of the new node.
        node_type: Type of the node (Sprite2D, CollisionShape2D, etc.).
        parent: Parent node path (default '.' = root).

    Returns:
        Dict with status.
    """
    scene_path = _project_relative_path(scene_path)
    full_path = Path(project_path) / scene_path
    if not full_path.exists():
        return {"status": "error", "message": f"Scene not found: {scene_path}"}

    node_line = f'\n[node name="{node_name}" type="{node_type}" parent="{parent}"]\n'
    with open(full_path, "a", encoding="utf-8") as f:
        f.write(node_line)

    return {
        "status": "ok",
        "node_name": node_name,
        "node_type": node_type,
        "parent": parent,
    }


def set_node_property(
    project_path: str,
    scene_path: str,
    node_name: str,
    property_name: str,
    value: str,
) -> dict:
    """Set or create a property assignment inside a .tscn node section."""
    scene_path = _project_relative_path(scene_path)
    full_path = Path(project_path) / scene_path
    if not full_path.exists():
        return {"status": "error", "message": f"Scene not found: {scene_path}"}

    text = full_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    start = None
    end = len(lines)
    node_re = re.compile(r'^\[node\b.*\bname="' + re.escape(node_name) + r'"')

    for idx, line in enumerate(lines):
        if line.startswith("[node ") and node_re.search(line):
            start = idx
            end = len(lines)
            continue
        if start is not None and idx > start and line.startswith("[") and line.endswith("]"):
            end = idx
            break

    if start is None:
        return {"status": "error", "message": f"Node not found: {node_name}"}

    literal = _scene_literal(value)
    prop_re = re.compile(r"^" + re.escape(property_name) + r"\s*=")
    prop_line = None
    for idx in range(start + 1, end):
        if prop_re.match(lines[idx].strip()):
            prop_line = idx
            break

    assignment = f"{property_name} = {literal}"
    if prop_line is None:
        lines.insert(end, assignment)
    else:
        lines[prop_line] = assignment
    full_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return {
        "status": "ok",
        "scene_path": scene_path,
        "node_name": node_name,
        "property": property_name,
        "value": literal,
    }


def set_control_layout(
    project_path: str,
    scene_path: str,
    node_name: str,
    left: float | None = None,
    top: float | None = None,
    right: float | None = None,
    bottom: float | None = None,
) -> dict:
    """Set Control margin properties for a node."""
    updates = {
        "margin_left": left,
        "margin_top": top,
        "margin_right": right,
        "margin_bottom": bottom,
    }
    changed = {}
    last = None
    for prop, val in updates.items():
        if val is None:
            continue
        last = set_node_property(project_path, scene_path, node_name, prop, str(float(val)))
        if last.get("status") != "ok":
            return last
        changed[prop] = float(val)
    if not changed:
        return {"status": "error", "message": "No margin values supplied"}
    return {
        "status": "ok",
        "scene_path": scene_path,
        "node_name": node_name,
        "changed": changed,
    }


# ---------- internal helpers ----------

def _generate_uid() -> str:
    """Generate a UID for scene files using uuid4 for uniqueness."""
    import uuid
    return uuid.uuid4().hex[:12]


def _project_relative_path(path: str) -> str:
    path = str(path).strip()
    if path.startswith("res://"):
        return path[len("res://"):]
    return path.lstrip("/")


def _parse_tag_attrs(attr_string: str) -> dict:
    """Parse tag attributes like 'name="Foo" type="Node2D"'."""
    attrs = {}
    import re
    for match in re.finditer(r'(\w+)="([^"]*)"', attr_string):
        attrs[match.group(1)] = match.group(2)
    for match in re.finditer(r'(\w+)=(\d+)', attr_string):
        attrs[match.group(1)] = match.group(2)
    return attrs


def _store_section(section, attrs, nodes, ext_resources, sub_resources, connections):
    """Store parsed section into the appropriate list."""
    if section == "node":
        nodes.append(attrs)
    elif section == "ext_resource":
        ext_resources.append(attrs)
    elif section == "sub_resource":
        sub_resources.append(attrs)
    elif section == "connection":
        connections.append(attrs)


def _scene_literal(value: str) -> str:
    value = str(value).strip()
    if not value:
        return '""'
    if value[0] in {'"', "'"} or value.startswith(("Vector", "Color(", "Pool", "Packed", "ExtResource(", "SubResource(")):
        return value
    if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
        return value
    if value.lower() in {"true", "false", "null"}:
        return value.lower()
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
