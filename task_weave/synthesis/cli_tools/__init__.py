"""CLI tool registry helpers for file-based synthesis apps."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from typing import Any

from task_weave.synthesis.cli_tools.blender_native import normalize_blender_cli_command

try:
    from task_weave.synthesis.cli_tools.blender_cli_registry import BLENDER_CLI_TOOLS
except ImportError:
    # The maintained CLI-Anything binary is not present in the evaluation VM.
    # Fall back to the archived in-tree bpy templates, which expand to the
    # installed Blender executable and operate on the prepared .blend file.
    try:
        from task_weave.synthesis._archive_blender.cli_tools.blender_cli_registry import BLENDER_CLI_TOOLS
    except ImportError:
        BLENDER_CLI_TOOLS: list = []

DRAWIO_CLI_BIN = "/home/user/.local/bin/cli-anything-drawio"
LIBREOFFICE_CLI_BIN = "/home/user/.local/bin/cli-anything-libreoffice"
GIMP_CLI_BIN = "/home/user/.local/bin/cli-anything-gimp"
OBS_STUDIO_CLI_BIN = "/home/user/.local/bin/cli-anything-obs-studio"
KDENLIVE_CLI_BIN = "/home/user/.local/bin/cli-anything-kdenlive"
QGIS_CLI_BIN = "/home/user/.local/bin/cli-anything-qgis"
GODOT_CLI_BIN = "/home/user/.local/bin/cli-anything-godot"
AUDACITY_LIVE_CLI_BIN = "/home/user/.local/bin/cli-anything-audacity-live"
ZOTERO_CLI_BIN = "/home/user/.local/bin/cli-anything-zotero"


def _tool_definitions_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "app_forge" / "tool_definitions"


def _load_json_registry(filename: str) -> list[dict]:
    path = _tool_definitions_dir() / filename
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else []


def load_cli_registry(app_name: str = "blender") -> list[dict]:
    """Return registered CLI tools for the given app."""
    if app_name == "blender":
        # The legacy in-tree registry is optional. Prefer the maintained
        # official CLI-Anything definitions when that module is absent.
        legacy_tools = list(BLENDER_CLI_TOOLS)
        official_tools = _load_json_registry("cli-anything-blender.json")
        # The rollout agent sometimes emits the public cli-anything alias
        # (``blender_modifier_add``) while the in-tree bpy registry uses the
        # short form (``modifier_add``). Keep both names executable.
        known = {tool.get("name") for tool in legacy_tools}
        return legacy_tools + [tool for tool in official_tools if tool.get("name") not in known]
    if app_name == "drawio":
        return _load_json_registry("cli-anything-drawio.json")
    if app_name == "audacity":
        # Use the live (mod-script-pipe) CLI that drives the real Audacity GUI,
        # not the decoupled cli-anything-audacity.json project CLI.
        return _load_json_registry("cli-anything-audacity-live.json")
    if app_name == "qgis":
        return _load_json_registry("qgis-cli.json")
    if app_name == "godot":
        return _load_json_registry("godot-cli.json")
    return _load_json_registry(f"cli-anything-{app_name}.json")


def get_tools_by_family(family: str, tools: list[dict] | None = None) -> list[dict]:
    """Return tools belonging to a specific family."""
    tools = tools or BLENDER_CLI_TOOLS
    return [t for t in tools if t.get("family") == family]


def get_tool(name: str, tools: list[dict] | None = None) -> dict | None:
    """Look up a tool by name."""
    tools = tools or BLENDER_CLI_TOOLS
    for t in tools:
        if t["name"] == name:
            return t
    return None


def parse_cli_command(command: str, tools: list[dict] | None = None) -> dict[str, Any] | None:
    """Parse a CLI alias command string into tool name + params."""
    command = command.strip()
    if not command:
        return None

    try:
        parts = shlex.split(command)
    except ValueError:
        parts = command.split()

    if not parts:
        return None

    tool_name = parts[0]
    tool_def = get_tool(tool_name, tools=tools)
    if tool_def is None:
        return None

    params: dict[str, Any] = {}
    positional: list[str] = []
    i = 1
    while i < len(parts):
        token = parts[i]
        if token.startswith("--"):
            key = token[2:]
            if "=" in key:
                key, value = key.split("=", 1)
                if key in params:
                    existing = params[key]
                    if isinstance(existing, list):
                        existing.append(value)
                    else:
                        params[key] = [existing, value]
                else:
                    params[key] = value
                i += 1
            elif i + 1 < len(parts) and not parts[i + 1].startswith("--"):
                value = parts[i + 1]
                if key in params:
                    existing = params[key]
                    if isinstance(existing, list):
                        existing.append(value)
                    else:
                        params[key] = [existing, value]
                else:
                    params[key] = value
                i += 2
            else:
                params[key] = "true"
                i += 1
        elif token.startswith("-") and len(token) > 1 and token[1].isalpha():
            key = token[1:]
            if "=" in key:
                key, value = key.split("=", 1)
                if key in params:
                    existing = params[key]
                    if isinstance(existing, list):
                        existing.append(value)
                    else:
                        params[key] = [existing, value]
                else:
                    params[key] = value
                i += 1
            elif i + 1 < len(parts) and not parts[i + 1].startswith("-"):
                value = parts[i + 1]
                if key in params:
                    existing = params[key]
                    if isinstance(existing, list):
                        existing.append(value)
                    else:
                        params[key] = [existing, value]
                else:
                    params[key] = value
                i += 2
            else:
                params[key] = "true"
                i += 1
        else:
            positional.append(token)
            i += 1
    if positional:
        params["_args"] = positional

    for pname, pdef in tool_def.get("params", {}).items():
        if pname not in params and not pdef.get("required", False):
            default = pdef.get("default", "")
            if default != "":
                params[pname] = str(default)

    return {"tool": tool_name, "params": params}


def expand_tool(
    tool_name: str,
    params: dict[str, Any],
    blend_file: str,
    tools: list[dict] | None = None,
) -> str | None:
    """Expand a CLI alias into an executable shell command when supported."""
    tool_def = get_tool(tool_name, tools=tools)
    if tool_def is None:
        return None

    if tool_name.startswith("drawio_"):
        return _expand_drawio_tool(tool_name, params, blend_file)
    if tool_name.startswith("libreoffice_"):
        return _expand_libreoffice_tool(tool_name, params, blend_file)
    if tool_name.startswith("kdenlive_"):
        return _expand_kdenlive_tool(tool_name, params, blend_file)
    if tool_name.startswith("qgis_"):
        return _expand_qgis_tool(tool_name, params, blend_file, tool_def)
    if tool_name.startswith("godot_"):
        return _expand_godot_tool(tool_name, params, blend_file, tool_def)
    if tool_name.startswith("audacity_"):
        return _expand_audacity_live_tool(tool_name, params)
    if tool_name.startswith("zotero_"):
        return _expand_zotero_tool(tool_def, params)
    if tool_name == "blender_modifier_add":
        return _expand_blender_modifier_add(params, blend_file)

    # Only Blender registry tools have a bpy expansion template.
    template = tool_def.get("bpy_template")
    if not template:
        return None

    code = template
    for key, value in params.items():
        code = code.replace("{" + key + "}", str(value))

    # Replace any remaining unreferenced placeholders with empty string so that
    # template guards like `if "{param}":` evaluate to falsy when the param was
    # not supplied, instead of leaving a literal "{param}" (truthy) that causes
    # a SyntaxError on the next line.
    code = re.sub(r"\{(\w+)\}", "", code)

    escaped_code = code.replace("'", "'\\''")
    return f"blender -b '{blend_file}' --python-expr '{escaped_code}'"


def _expand_blender_modifier_add(params: dict[str, Any], blend_file: str) -> str | None:
    """Compatibility path for the public Blender modifier alias.

    It operates directly on the prepared .blend file rather than the separate
    CLI-Anything JSON project format, preserving the benchmark's seed scene.
    """
    if not blend_file:
        return None
    positional = params.get("_args", [])
    modifier = str(positional[0] if positional else params.get("modifier_type", "")).strip()
    object_ref = str(params.get("object", "")).strip()
    name = str(params.get("name", modifier or "Modifier")).strip()
    if not modifier or not object_ref:
        return None
    modifier_type = {
        "subdivision_surface": "SUBSURF",
        "subsurf": "SUBSURF",
        "bevel": "BEVEL",
        "solidify": "SOLIDIFY",
        "mirror": "MIRROR",
        "array": "ARRAY",
    }.get(modifier.lower(), modifier.upper())
    viewport_levels = "2"
    for value in params.get("param", []) if isinstance(params.get("param"), list) else [params.get("param", "")]:
        if isinstance(value, str) and value.startswith("viewport_levels="):
            viewport_levels = value.split("=", 1)[1]
    escaped = (
        "import bpy; "
        f"objs=[o for o in bpy.context.scene.objects if o.type=='MESH']; ref={object_ref!r}; "
        "obj=(objs[int(ref)] if ref.isdigit() and int(ref)<len(objs) else bpy.data.objects.get(ref)); "
        "assert obj is not None, 'object not found'; "
        f"mod=obj.modifiers.new(name={name!r}, type={modifier_type!r}); "
        f"mod.levels=int({viewport_levels!r}); mod.render_levels=int({viewport_levels!r}); "
        "bpy.context.view_layer.objects.active=obj; obj.select_set(True); "
        "bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath)"
    ).replace("'", "'\\''")
    return f"blender -b '{blend_file}' --python-expr '{escaped}'"


def _expand_zotero_tool(tool_def: dict[str, Any], params: dict[str, Any]) -> str | None:
    """Expand Zotero registry aliases to the installed CLI-Anything binary.

    Zotero's registry uses descriptive aliases such as
    ``zotero_collection_create`` while the VM executable uses nested Click
    commands (``cli-anything-zotero collection create``).  Leaving aliases
    unexpanded causes a misleading shell ``rc=127`` despite a healthy CLI.
    """
    usage = str(tool_def.get("usage", "") or "").strip()
    if not usage:
        return None
    try:
        usage_parts = shlex.split(usage)
    except ValueError:
        return None

    prefix: list[str] = []
    for token in usage_parts:
        if token.startswith("<") or token.startswith("[") or token.startswith("--"):
            break
        prefix.append(token)
    if not prefix or Path(prefix[0]).name != "cli-anything-zotero":
        return None
    prefix[0] = ZOTERO_CLI_BIN

    command = list(prefix)
    command.extend(str(value) for value in params.get("_args", []))
    for key, value in params.items():
        if key == "_args" or value in (None, "", "false", False):
            continue
        flag = f"--{key.replace('_', '-')}"
        values = value if isinstance(value, list) else [value]
        for item in values:
            command.append(flag)
            if item not in ("true", True):
                command.append(str(item))
    return " ".join(_quote(part) for part in command)


def normalize_cli_command(command: str, project_file: str = "") -> str:
    """Normalize executable CLI commands with runner-known file context.

    The model still sees complete public command forms. For Blender, public
    CLI-Anything commands are routed to native Blender because Indomain seeds
    are real ``.blend`` files while that package expects JSON sidecars.
    """
    if not project_file:
        return command
    if _has_shell_metachar(command):
        return _normalize_drawio_shell_command(command, project_file)
    try:
        parts = shlex.split(command)
    except ValueError:
        return command
    if not parts:
        return command
    binary_name = Path(parts[0]).name
    if binary_name == "cli-anything-blender":
        return normalize_blender_cli_command(parts, project_file) or command
    if len(parts) >= 3 and binary_name.startswith("python") and parts[1] == "-m" and parts[2] == "cli_anything.gimp":
        return _normalize_gimp_command([GIMP_CLI_BIN, *parts[3:]], project_file)
    if binary_name == "cli-anything-gimp":
        return _normalize_gimp_command(parts, project_file)
    if binary_name == "cli-anything-obs-studio":
        return _normalize_project_command(parts, project_file, OBS_STUDIO_CLI_BIN)
    if binary_name == "cli-anything-libreoffice":
        return _normalize_libreoffice_command(parts, project_file)
    if binary_name == "cli-anything-kdenlive":
        return _normalize_project_command(parts, project_file, KDENLIVE_CLI_BIN)
    if binary_name == "cli-anything-qgis":
        if "layer" in parts and "filter-attribute" in parts:
            layer = ""
            field = ""
            value = ""
            for idx, token in enumerate(parts):
                if token == "--layer" and idx + 1 < len(parts):
                    layer = parts[idx + 1]
                elif token.startswith("--layer="):
                    layer = token.split("=", 1)[1]
                elif token == "--field" and idx + 1 < len(parts):
                    field = parts[idx + 1]
                elif token.startswith("--field="):
                    field = token.split("=", 1)[1]
                elif token == "--value" and idx + 1 < len(parts):
                    value = parts[idx + 1]
                elif token.startswith("--value="):
                    value = token.split("=", 1)[1]
            return _qgis_filter_attribute_shell(project_file, layer, field, value) or command
        if "layout" in parts and "sync-extent" in parts:
            layout = ""
            for idx, token in enumerate(parts):
                if token == "--layout" and idx + 1 < len(parts):
                    layout = parts[idx + 1]
                elif token.startswith("--layout="):
                    layout = token.split("=", 1)[1]
            return _qgis_layout_sync_extent_shell(project_file, layout) or command
        return _normalize_project_command(parts, project_file, QGIS_CLI_BIN)
    if binary_name == "cli-anything-godot":
        return _normalize_godot_command(parts, project_file)
    if binary_name == "cli-anything-audacity-live":
        parts = list(parts)
        parts[0] = AUDACITY_LIVE_CLI_BIN
        return " ".join(_quote(part) for part in parts)
    if binary_name == "cli-anything-zotero":
        # The base VM can expose an older /usr/local/bin harness. Raw complete
        # commands must use the rollout-installed user binary just like
        # registry aliases do.
        parts = list(parts)
        parts[0] = ZOTERO_CLI_BIN
        return " ".join(_quote(part) for part in parts)
    if binary_name != "cli-anything-drawio":
        return command
    parts[0] = DRAWIO_CLI_BIN

    normalized: list[str] = []
    replaced = False
    i = 0
    insert_at = 1
    subcommand = ""
    for idx, token in enumerate(parts):
        if token in {"project", "shape", "connect", "page", "export", "session"} and idx + 1 < len(parts):
            subcommand = f"{token} {parts[idx + 1]}"
            break
    while i < len(parts):
        token = parts[i]
        if token == "--project":
            normalized.append(token)
            if i + 1 < len(parts):
                normalized.append(parts[i + 1])
            replaced = True
            i += 2 if i + 1 < len(parts) else 1
            continue
        if token.startswith("--project="):
            normalized.append(token)
            replaced = True
            i += 1
            continue
        normalized.append(token)
        if token == "--json":
            insert_at = len(normalized)
        i += 1

    if not replaced and subcommand not in {"project new", "project open"}:
        normalized[insert_at:insert_at] = ["--project", str(project_file)]
    return " ".join(_quote(part) for part in normalized)


def _normalize_gimp_command(parts: list[str], project_file: str) -> str:
    """Normalize GIMP CLI commands to the installed binary and prepared sidecar."""
    return _normalize_project_command(parts, project_file, GIMP_CLI_BIN)


def _expand_audacity_live_tool(tool_name: str, params: dict[str, Any]) -> str | None:
    args = [str(v) for v in params.get("_args", [])]

    def opt(name: str, *aliases: str, default: str = "") -> str:
        for key in (name, *aliases):
            if key in params and params[key] != "":
                return str(params[key])
        return default

    def region_args() -> list[str]:
        start = opt("start", "start_s", "start_sec")
        end = opt("end", "end_s", "end_sec")
        return ["--start", _quote(start), "--end", _quote(end)] if start and end else []

    base = [AUDACITY_LIVE_CLI_BIN]

    if tool_name == "audacity_import":
        path = args[0] if args else opt("path", "file", "audio_path")
        return " ".join(base + ["import", _quote(path)]) if path else None
    if tool_name == "audacity_get_info":
        info_type = args[0] if args else opt("type", default="Tracks")
        return " ".join(base + ["get-info", "--type", _quote(info_type)])
    if tool_name == "audacity_select_all":
        return " ".join(base + ["select-all"])
    if tool_name == "audacity_select_time":
        start = args[0] if len(args) > 0 else opt("start", "start_s", "start_sec")
        end = args[1] if len(args) > 1 else opt("end", "end_s", "end_sec")
        return " ".join(base + ["select-time", _quote(start), _quote(end)]) if start and end else None
    if tool_name == "audacity_select_tracks":
        track = args[0] if args else opt("track", "track_index")
        count = opt("count", default="1")
        return " ".join(base + ["select-tracks", _quote(track), "--count", _quote(count)]) if track != "" else None
    if tool_name == "audacity_track_new":
        track_type = opt("type", "track_type", default="mono")
        return " ".join(base + ["track-new", "--type", _quote(track_type)])
    if tool_name == "audacity_amplify":
        gain = opt("gain-db", "gain_db", "db", "amount")
        return " ".join(base + ["amplify", "--gain-db", _quote(gain)] + region_args()) if gain else None
    if tool_name == "audacity_normalize":
        peak = opt("peak-db", "peak_db", "db", default="-3")
        return " ".join(base + ["normalize", "--peak-db", _quote(peak)] + region_args())
    if tool_name == "audacity_fade_in":
        return " ".join(base + ["fade-in"] + region_args())
    if tool_name == "audacity_fade_out":
        return " ".join(base + ["fade-out"] + region_args())
    if tool_name == "audacity_reverse":
        return " ".join(base + ["reverse"] + region_args())
    if tool_name == "audacity_change_pitch":
        percent = opt("percent", "amount")
        return " ".join(base + ["change-pitch", "--percent", _quote(percent)] + region_args()) if percent else None
    if tool_name == "audacity_change_speed":
        percent = opt("percent", "amount")
        return " ".join(base + ["change-speed", "--percent", _quote(percent)] + region_args()) if percent else None
    if tool_name == "audacity_label_add":
        start = args[0] if args else opt("start", "start_s", "start_sec")
        text = opt("text", "label")
        end = opt("end", "end_s", "end_sec")
        parts = base + ["label-add", _quote(start)]
        if end:
            parts.extend(["--end", _quote(end)])
        parts.extend(["--text", _quote(text)])
        return " ".join(parts) if start and text else None
    if tool_name == "audacity_export":
        path = args[0] if args else opt("path", "output", "output_path", "result_path")
        channels = opt("channels")
        parts = base + ["export", _quote(path)]
        if channels:
            parts.extend(["--channels", _quote(channels)])
        if opt("selection-only", "selection_only").lower() in ("1", "true", "yes"):
            parts.append("--selection-only")
        return " ".join(parts) if path else None
    if tool_name == "audacity_run":
        command = " ".join(args) if args else opt("command", "cmd")
        return " ".join(base + ["run", _quote(command)]) if command else None
    return None


def _normalize_project_command(parts: list[str], project_file: str, binary: str) -> str:
    """Normalize a --project style CLI command to the installed binary/current project."""
    parts = list(parts)
    parts[0] = binary

    normalized: list[str] = []
    replaced = False
    i = 0
    insert_at = 1
    while i < len(parts):
        token = parts[i]
        if token == "--project":
            normalized.extend([token, str(project_file)])
            replaced = True
            i += 2 if i + 1 < len(parts) else 1
            continue
        if token.startswith("--project="):
            normalized.append(f"--project={project_file}")
            replaced = True
            i += 1
            continue
        normalized.append(token)
        if token == "--json":
            insert_at = len(normalized)
        i += 1

    if not replaced:
        normalized[insert_at:insert_at] = ["--project", str(project_file)]
    return " ".join(_quote(part) for part in normalized)


def _normalize_godot_command(parts: list[str], project_file: str) -> str:
    """Normalize Godot CLI direct commands to the installed binary/current project."""
    parts = list(parts)
    parts[0] = GODOT_CLI_BIN
    normalized = shlex.split(_normalize_project_command(parts, project_file, GODOT_CLI_BIN))
    project = _godot_project({}, project_file)
    for idx in range(len(normalized) - 2):
        subcommand = (normalized[idx], normalized[idx + 1])
        if subcommand == ("scene", "save"):
            return " ".join(_quote(part) for part in normalized[:idx] + ["project", "reimport"])
        if subcommand in {
            ("scene", "create"),
            ("scene", "read"),
            ("scene", "add-node"),
            ("scene", "set-property"),
            ("scene", "set-control-layout"),
            ("script", "run"),
            ("script", "validate"),
            ("script", "read"),
            ("script", "write"),
            ("script", "append"),
        }:
            normalized[idx + 2] = _godot_rel_path(project, normalized[idx + 2])
            if subcommand == ("scene", "set-property") and "--value" not in normalized:
                option_value_indices = set()
                for opt_idx, token in enumerate(normalized):
                    if token in {"--node", "--property", "--value"} and opt_idx + 1 < len(normalized):
                        option_value_indices.add(opt_idx + 1)
                extras = [
                    pos
                    for pos in range(idx + 3, len(normalized))
                    if pos not in option_value_indices and not normalized[pos].startswith("--")
                ]
                if extras:
                    value_pos = extras[-1]
                    value = normalized.pop(value_pos)
                    normalized.extend(["--value", value])
            if subcommand in {("script", "run"), ("script", "inline")}:
                if "--timeout" in normalized:
                    timeout_idx = normalized.index("--timeout")
                    if timeout_idx + 1 < len(normalized):
                        normalized[timeout_idx + 1] = _godot_timeout(normalized[timeout_idx + 1])
                else:
                    normalized.extend(["--timeout", _godot_timeout(None)])
            break
    return " ".join(_quote(part) for part in normalized)


def _normalize_libreoffice_command(parts: list[str], project_file: str) -> str:
    """Normalize LibreOffice CLI commands and keep Calc sheet creation append-only."""
    parts = list(parts)
    parts[0] = LIBREOFFICE_CLI_BIN

    normalized: list[str] = []
    replaced = False
    i = 0
    insert_at = 1
    while i < len(parts):
        token = parts[i]
        if token == "--project":
            normalized.extend([token, str(project_file)])
            replaced = True
            i += 2 if i + 1 < len(parts) else 1
            continue
        if token.startswith("--project="):
            normalized.append(f"--project={project_file}")
            replaced = True
            i += 1
            continue
        normalized.append(token)
        if token == "--json":
            insert_at = len(normalized)
        i += 1

    if not replaced:
        normalized[insert_at:insert_at] = ["--project", str(project_file)]

    if "calc" in normalized and "add-sheet" in normalized:
        cleaned: list[str] = []
        i = 0
        while i < len(normalized):
            token = normalized[i]
            if token == "--position":
                i += 2 if i + 1 < len(normalized) else 1
                continue
            if token.startswith("--position="):
                i += 1
                continue
            cleaned.append(token)
            i += 1
        normalized = cleaned

    return " ".join(_quote(part) for part in normalized)


def _has_shell_metachar(command: str) -> bool:
    return any(token in command for token in ("|", ">", "<", "&&", "||", ";"))


def _normalize_drawio_shell_command(command: str, project_file: str) -> str:
    """Normalize draw.io binary/project in a shell command without changing pipes."""
    if not re.match(r"\s*(?:\S*/)?cli-anything-drawio\b", command):
        return command
    out = re.sub(
        r"(?P<prefix>\s*)(?:\S*/)?cli-anything-drawio\b",
        lambda m: f"{m.group('prefix')}{DRAWIO_CLI_BIN}",
        command,
        count=1,
    )
    project_pattern = r"--project(?P<sep>=|\s+)(?:\"[^\"]*\"|'[^']*'|\S+)"

    if re.search(project_pattern, out):
        return out
    if re.search(r"\bproject\s+(?:new|open)\b", out):
        return out
    project = _quote(project_file)
    if re.search(r"\s--json(?:\s|$)", out):
        return re.sub(r"(\s--json)(?=\s|$)", rf"\1 --project {project}", out, count=1)
    return re.sub(
        re.escape(DRAWIO_CLI_BIN),
        f"{DRAWIO_CLI_BIN} --project {project}",
        out,
        count=1,
    )


def _quote(value: Any) -> str:
    return shlex.quote(str(value))


def _drawio_project(params: dict[str, Any], blend_file: str) -> str:
    # The runner knows the prepared VM path. Prefer it over model-supplied
    # paths so small path drift such as missing /Documents does not break CLI.
    return str(blend_file or params.get("project") or params.get("path") or "")


def _drawio_args(params: dict[str, Any]) -> list[str]:
    args = params.get("_args", [])
    return args if isinstance(args, list) else []


def _strip_drawio_prefix(args: list[str], *prefix: str) -> list[str]:
    if len(args) >= len(prefix) and [str(x) for x in args[:len(prefix)]] == list(prefix):
        return args[len(prefix):]
    return args


def _append_option(parts: list[str], flag: str, value: Any) -> None:
    if value not in (None, ""):
        parts.extend([flag, _quote(value)])


def _append_drawio_page(parts: list[str], params: dict[str, Any]) -> None:
    _append_option(parts, "--page", params.get("page") or params.get("page_index"))


def _expand_drawio_tool(tool_name: str, params: dict[str, Any], blend_file: str) -> str | None:
    """Expand draw.io registry aliases into cli-anything-drawio shell commands."""
    project = _drawio_project(params, blend_file)
    args = _drawio_args(params)

    if tool_name == "drawio_project_new":
        preset = params.get("preset") or (args[0] if args and args[0] != "-o" else "letter")
        output = params.get("o") or params.get("output") or params.get("output_path")
        if not output and args:
            if args[0] == "-o" and len(args) > 1:
                output = args[1]
            elif args[0] != "project":
                output = args[0]
        if not output:
            return None
        return " ".join([DRAWIO_CLI_BIN, "--json", "project", "new", "--preset", _quote(preset), "-o", _quote(output)])

    if not project:
        return None
    base = [DRAWIO_CLI_BIN, "--json", "--project", _quote(project)]

    if tool_name == "drawio_project_open":
        return " ".join([DRAWIO_CLI_BIN, "--json", "project", "open", _quote(project)])
    if tool_name == "drawio_project_save":
        return " ".join(base + ["project", "save"])
    if tool_name == "drawio_project_info":
        return " ".join(base + ["project", "info"])
    if tool_name == "drawio_project_xml":
        return " ".join(base + ["project", "xml"])
    if tool_name == "drawio_shape_list":
        parts = base + ["shape", "list"]
        _append_drawio_page(parts, params)
        return " ".join(parts)
    if tool_name == "drawio_connect_list":
        parts = base + ["connect", "list"]
        _append_drawio_page(parts, params)
        return " ".join(parts)
    if tool_name == "drawio_page_list":
        return " ".join(base + ["page", "list"])

    if tool_name == "drawio_shape_add":
        args = _strip_drawio_prefix(args, "shape", "add")
        shape = params.get("shape") or (args[0] if args else "rectangle")
        parts = base + ["shape", "add", _quote(shape)]
        _append_option(parts, "--label", params.get("label") or params.get("text"))
        for key in ("x", "y", "width", "height"):
            _append_option(parts, f"--{key}", params.get(key))
        _append_drawio_page(parts, params)
        return " ".join(parts)

    if tool_name == "drawio_shape_remove":
        args = _strip_drawio_prefix(args, "shape", "remove")
        shape_id = params.get("shape_id") or params.get("id") or (args[0] if args else "")
        if not shape_id:
            return None
        parts = base + ["shape", "remove", _quote(shape_id)]
        _append_drawio_page(parts, params)
        return " ".join(parts)

    if tool_name == "drawio_shape_label":
        args = _strip_drawio_prefix(args, "shape", "label")
        shape_id = params.get("shape_id") or params.get("id") or (args[0] if args else "")
        text = params.get("text") or params.get("label") or (args[1] if len(args) > 1 else "")
        if not (shape_id and text):
            return None
        parts = base + ["shape", "label", _quote(shape_id), _quote(text)]
        _append_drawio_page(parts, params)
        return " ".join(parts)

    if tool_name == "drawio_shape_style":
        args = _strip_drawio_prefix(args, "shape", "style")
        shape_id = params.get("shape_id") or params.get("id") or (args[0] if args else "")
        if not shape_id:
            return None
        # CLI accepts one key-value pair at a time: shape style CELL_ID KEY VALUE
        # Build multiple commands joined by " && " if multiple style props given
        style_keys = ("fillColor", "strokeColor", "fontColor", "fontSize", "rounded", "dashed", "strokeWidth", "opacity")
        commands = []
        for key in style_keys:
            val = params.get(key)
            if val is not None:
                cmd_parts = base + ["shape", "style", _quote(shape_id), key, _quote(str(val))]
                _append_drawio_page(cmd_parts, params)
                commands.append(" ".join(cmd_parts))
        # Also handle generic key/value from args
        if len(args) >= 3 and not commands:
            cmd_parts = base + ["shape", "style", _quote(args[0]), args[1], _quote(args[2])]
            _append_drawio_page(cmd_parts, params)
            commands.append(" ".join(cmd_parts))
        return " && ".join(commands) if commands else None

    if tool_name == "drawio_connect_add":
        args = _strip_drawio_prefix(args, "connect", "add")
        source = params.get("source") or params.get("source_id") or (args[0] if args else "")
        target = params.get("target") or params.get("target_id") or (args[1] if len(args) > 1 else "")
        if not source or not target:
            return None
        parts = base + ["connect", "add", _quote(source), _quote(target)]
        _append_option(parts, "--label", params.get("label"))
        _append_option(parts, "--style", params.get("style"))
        _append_drawio_page(parts, params)
        return " ".join(parts)

    if tool_name == "drawio_connect_remove":
        args = _strip_drawio_prefix(args, "connect", "remove")
        edge_id = params.get("edge_id") or params.get("id") or (args[0] if args else "")
        if not edge_id:
            return None
        parts = base + ["connect", "remove", _quote(edge_id)]
        _append_drawio_page(parts, params)
        return " ".join(parts)

    if tool_name == "drawio_connect_label":
        args = _strip_drawio_prefix(args, "connect", "label")
        edge_id = params.get("edge_id") or params.get("id") or (args[0] if args else "")
        text = params.get("text") or params.get("label") or (args[1] if len(args) > 1 else "")
        if not (edge_id and text):
            return None
        parts = base + ["connect", "label", _quote(edge_id), _quote(text)]
        _append_drawio_page(parts, params)
        return " ".join(parts)

    if tool_name == "drawio_connect_style":
        args = _strip_drawio_prefix(args, "connect", "style")
        edge_id = params.get("edge_id") or params.get("id") or (args[0] if args else "")
        key = params.get("key") or (args[1] if len(args) > 1 else "")
        value = params.get("value") or (args[2] if len(args) > 2 else "")
        if not (edge_id and key and value):
            return None
        parts = base + ["connect", "style", _quote(edge_id), _quote(key), _quote(value)]
        _append_drawio_page(parts, params)
        return " ".join(parts)

    if tool_name == "drawio_page_add":
        args = _strip_drawio_prefix(args, "page", "add")
        name = params.get("name") or params.get("label") or (args[0] if args else "")
        return " ".join(base + ["page", "add", "--name", _quote(name)]) if name else None
    if tool_name == "drawio_page_remove":
        args = _strip_drawio_prefix(args, "page", "remove")
        name = params.get("name") or params.get("page") or (args[0] if args else "")
        return " ".join(base + ["page", "remove", _quote(name)]) if name else None
    if tool_name == "drawio_page_rename":
        args = _strip_drawio_prefix(args, "page", "rename")
        old = params.get("old_name") or params.get("old") or (args[0] if args else "")
        new = params.get("new_name") or params.get("new") or (args[1] if len(args) > 1 else "")
        return " ".join(base + ["page", "rename", _quote(old), _quote(new)]) if old and new else None

    if tool_name == "drawio_export_render":
        output = params.get("output_path") or params.get("path") or params.get("o") or (args[0] if args else "")
        fmt = params.get("f") or params.get("format")
        if not fmt and output and "." in str(output):
            fmt = str(output).rsplit(".", 1)[1]
        return " ".join(base + ["export", "render", _quote(output), "-f", _quote(fmt or "png")]) if output else None

    return None


def _lo_project(params: dict[str, Any], blend_file: str) -> str:
    return str(params.get("project") or params.get("path") or blend_file or "")


def _lo_args(params: dict[str, Any]) -> list[str]:
    args = params.get("_args", [])
    return args if isinstance(args, list) else []


def _kdenlive_project(params: dict[str, Any], blend_file: str) -> str:
    return str(params.get("project") or params.get("path") or blend_file or "")


def _kdenlive_args(params: dict[str, Any]) -> list[str]:
    args = params.get("_args", [])
    if not isinstance(args, list):
        return []
    if args and str(args[0]).endswith((".kdenlive-cli.json", ".kdenlive")):
        return args[1:]
    return args


def _qgis_project(params: dict[str, Any], blend_file: str) -> str:
    return str(params.get("project_path") or params.get("project") or params.get("path") or blend_file or "")


def _qgis_args(params: dict[str, Any]) -> list[str]:
    args = params.get("_args", [])
    if not isinstance(args, list):
        return []
    if args and str(args[0]).endswith((".qgs", ".qgz")):
        return args[1:]
    return args


def _strip_qgis_prefix(args: list[str], *prefix: str) -> list[str]:
    if len(args) >= len(prefix) and [str(x) for x in args[:len(prefix)]] == list(prefix):
        return args[len(prefix):]
    return args


def _godot_project(params: dict[str, Any], blend_file: str) -> str:
    return str(
        params.get("project_dir")
        or params.get("project_path")
        or params.get("project")
        or params.get("path")
        or blend_file
        or ""
    )


def _godot_args(params: dict[str, Any]) -> list[str]:
    args = params.get("_args", [])
    if not isinstance(args, list):
        return []
    if args and str(args[0]).endswith((".godot", "project.godot")):
        return args[1:]
    return [str(arg) for arg in args]


def _strip_godot_prefix(args: list[str], *prefix: str) -> list[str]:
    if len(args) >= len(prefix) and [str(x) for x in args[:len(prefix)]] == list(prefix):
        return args[len(prefix):]
    return args


def _godot_rel_path(project: str, path: Any) -> str:
    value = str(path or "").strip()
    if not value:
        return ""
    if value.startswith("res://"):
        return value[len("res://"):]
    project = str(project or "").rstrip("/")
    if project and value.startswith(project + "/"):
        return value[len(project) + 1:]
    project_no_slash = project.lstrip("/")
    if project_no_slash and value.startswith(project_no_slash + "/"):
        return value[len(project_no_slash) + 1:]
    return value.lstrip("/")


def _godot_timeout(value: Any, default: int = 30) -> str:
    try:
        return str(max(default, int(float(value))))
    except Exception:
        return str(default)


def _qgis_flag_args(params: dict[str, Any], exclude: set[str]) -> list[str]:
    parts: list[str] = []
    for key, value in params.items():
        if key in exclude or key == "_args" or value in (None, "", "true", "false"):
            continue
        values = value if isinstance(value, list) else [value]
        for item in values:
            parts.extend([f"--{key.replace('_', '-')}", _quote(item)])
    return parts


def _qgis_param_args(params: dict[str, Any], exclude: set[str]) -> list[str]:
    parts: list[str] = []
    param_values = params.get("param")
    if param_values:
        values = param_values if isinstance(param_values, list) else [param_values]
        for value in values:
            parts.extend(["--param", _quote(value)])
    for key, value in params.items():
        if key in exclude or key in {"_args", "param"} or value in (None, "", "true", "false"):
            continue
        values = value if isinstance(value, list) else [value]
        for item in values:
                parts.extend(["--param", _quote(f"{key}={item}")])
    return parts


def _qgis_reload_gui_shell(project_path: str) -> str:
    quoted = _quote(project_path)
    return (
        f"{QGIS_CLI_BIN} --sync-gui --json --project {quoted} project open {quoted} "
        ">/dev/null 2>&1 || true"
    )


def _qgis_filter_attribute_shell(project_path: str, layer_name: str, field: str, value: str) -> str | None:
    if not (project_path and layer_name and field):
        return None
    expr = f'"{field}" = {value!r}'
    script = f"""python3 - <<'PY'
from pathlib import Path
import re

project = Path({json.dumps(project_path)})
layer_name = {json.dumps(layer_name)}
field = {json.dumps(field)}
expr = {json.dumps(expr)}

text = project.read_text(encoding='utf-8', errors='ignore')
layer_tag = f'<layername>{{layer_name}}</layername>'
idx = text.find(layer_tag)
if idx == -1:
    raise RuntimeError(f'layer not found: {{layer_name}}')
start = text.rfind('<maplayer', 0, idx)
end = text.find('</maplayer>', idx)
if start == -1 or end == -1:
    raise RuntimeError(f'layer block not found: {{layer_name}}')
end += len('</maplayer>')
block = text[start:end]
subset_re = re.compile(r'<subsetString>.*?</subsetString>', re.S)
replacement = f'<subsetString>{{expr}}</subsetString>'
if subset_re.search(block):
    block = subset_re.sub(replacement, block, count=1)
else:
    insert_at = block.find('<renderer-v2')
    if insert_at == -1:
        insert_at = block.find('<labeling')
    if insert_at == -1:
        insert_at = len(block)
    block = block[:insert_at] + '      ' + replacement + '\\n' + block[insert_at:]
text = text[:start] + block + text[end:]
project.write_text(text, encoding='utf-8')
print({{'ok': True, 'project': str(project), 'layer': layer_name, 'filter': expr}})
PY"""
    return f"{script}\n{_qgis_reload_gui_shell(project_path)}"


def _qgis_layout_sync_extent_shell(project_path: str, layout_name: str) -> str | None:
    if not (project_path and layout_name):
        return None
    script = f"""python3 - <<'PY'
from pathlib import Path
import json
import re

project = Path({json.dumps(project_path)})
layout_name = {json.dumps(layout_name)}

def walk_coords(obj):
    if isinstance(obj, (list, tuple)):
        if len(obj) == 2 and all(isinstance(v, (int, float)) for v in obj):
            yield float(obj[0]), float(obj[1])
        else:
            for item in obj:
                yield from walk_coords(item)

text = project.read_text(encoding='utf-8', errors='ignore')
subset_match = re.search(r'<subsetString>(.*?)</subsetString>', text, re.S)
if not subset_match:
    raise RuntimeError('no filtered layer found')
subset_expr = subset_match.group(1).strip()
layer_start = text.rfind('<maplayer', 0, subset_match.start())
layer_end = text.find('</maplayer>', subset_match.start())
if layer_start == -1 or layer_end == -1:
    raise RuntimeError('filtered layer block not found')
layer_end += len('</maplayer>')
layer_block = text[layer_start:layer_end]
source_match = re.search(r'<datasource>(.*?)</datasource>', layer_block, re.S)
if not source_match:
    raise RuntimeError('filtered layer datasource not found')
source = source_match.group(1).strip()
project_dir = project.parent
source_path = (project_dir / source).resolve()
if not source_path.exists():
    source_path = (project_dir / source.lstrip('./')).resolve()
data = json.loads(source_path.read_text(encoding='utf-8', errors='ignore'))
features = data.get('features') or []
filtered = features
expr_match = re.match(r'"([^"]+)"\\s*=\\s*[\\'\"]([^\\'\"]+)[\\'\"]', subset_expr)
if expr_match:
    field, wanted = expr_match.groups()
    filtered = [feature for feature in features if str((feature.get('properties') or {{}}).get(field, '')) == wanted]
coords = []
for feature in filtered:
    geom = feature.get('geometry') or {{}}
    coords.extend(walk_coords(geom.get('coordinates')))
if not coords:
    raise RuntimeError('no coordinates found for filtered extent')
x_vals = [pt[0] for pt in coords]
y_vals = [pt[1] for pt in coords]
xmin, xmax = min(x_vals), max(x_vals)
ymin, ymax = min(y_vals), max(y_vals)
span = max(xmax - xmin, ymax - ymin)
pad = max(span * 0.15, 0.002)
extent = f'{{xmin - pad}},{{ymin - pad}},{{xmax + pad}},{{ymax + pad}}'

layout_start = text.find(f'<Layout name={{json.dumps(layout_name)}}')
if layout_start == -1:
    layout_start = text.find(f'<Layout name="{layout_name}"')
if layout_start == -1:
    raise RuntimeError(f'layout not found: {{layout_name}}')
layout_end = text.find('</Layout>', layout_start)
if layout_end == -1:
    raise RuntimeError(f'layout block not found: {{layout_name}}')
layout_end += len('</Layout>')
layout_block = text[layout_start:layout_end]
map_item_re = re.compile(r'(<LayoutItem\\b[^>]*type=\"map\"[^>]*extent=\")([^\"]+)(\")', re.S)
layout_block, count = map_item_re.subn(lambda m: m.group(1) + extent + m.group(3), layout_block, count=1)
if count == 0:
    raise RuntimeError(f'no map item found in layout: {{layout_name}}')
text = text[:layout_start] + layout_block + text[layout_end:]

canvas_re = re.compile(r'(<mapcanvas\\b[^>]*>.*?<extent><xmin>)([^<]+)(</xmin><ymin>)([^<]+)(</ymin><xmax>)([^<]+)(</xmax><ymax>)([^<]+)(</ymax></extent>)', re.S)
text, canvas_count = canvas_re.subn(
    lambda m: m.group(1)
    + str(xmin - pad)
    + m.group(3)
    + str(ymin - pad)
    + m.group(5)
    + str(xmax + pad)
    + m.group(7)
    + str(ymax + pad)
    + m.group(9),
    text,
    count=1,
)

project.write_text(text, encoding='utf-8')
print(json.dumps({{'ok': True, 'project': str(project), 'layout': layout_name, 'extent': extent, 'filtered_subset': subset_expr, 'canvas_updated': bool(canvas_count)}}))
PY"""
    return f"{script}\n{_qgis_reload_gui_shell(project_path)}"


def _expand_godot_tool(
    tool_name: str,
    params: dict[str, Any],
    blend_file: str,
    tool_def: dict[str, Any],
) -> str | None:
    """Expand Godot registry aliases into real cli-anything-godot commands."""
    project = _godot_project(params, blend_file)
    args = _godot_args(params)

    base = [GODOT_CLI_BIN, "--json"]
    if project and tool_name not in {"godot_engine_version", "godot_engine_status", "godot_project_create"}:
        base.extend(["--project", _quote(project)])

    write_tools = {
        "godot_editor_open",
        "godot_project_create",
        "godot_project_reimport",
        "godot_project_set_setting",
        "godot_project_add_input_action",
        "godot_project_add_input_key",
        "godot_scene_create",
        "godot_scene_add_node",
        "godot_scene_set_property",
        "godot_scene_set_control_layout",
        "godot_script_run",
        "godot_script_inline",
        "godot_script_write",
        "godot_script_append",
    }
    if tool_name in write_tools:
        base.insert(1, "--sync-gui")

    if tool_name == "godot_engine_version":
        return " ".join([GODOT_CLI_BIN, "--json", "engine", "version"])
    if tool_name == "godot_engine_status":
        return " ".join([GODOT_CLI_BIN, "--json", "engine", "status"])
    if tool_name in {"godot_editor_open", "godot_project_reimport"}:
        return " ".join(base + ["project", "reimport"])
    if tool_name == "godot_project_create":
        target = params.get("project_dir") or params.get("project") or (args[0] if args else project)
        if not target:
            return None
        parts = [GODOT_CLI_BIN, "--sync-gui", "--json", "project", "create", _quote(target)]
        _append_option(parts, "--name", params.get("project_name") or params.get("name"))
        return " ".join(parts)
    if tool_name == "godot_project_info":
        return " ".join(base + ["project", "info"])
    if tool_name == "godot_project_scenes":
        return " ".join(base + ["project", "scenes"])
    if tool_name == "godot_project_scripts":
        return " ".join(base + ["project", "scripts"])
    if tool_name == "godot_project_resources":
        return " ".join(base + ["project", "resources"])
    if tool_name == "godot_project_set_setting":
        args = _strip_godot_prefix(args, "project", "set-setting")
        key = params.get("key") or (args[0] if args else "")
        value = params.get("value") or (args[1] if len(args) > 1 else "")
        if not key:
            return None
        parts = base + ["project", "set-setting", _quote(key), _quote(value)]
        _append_option(parts, "--section", params.get("section"))
        return " ".join(parts)
    if tool_name == "godot_project_add_input_action":
        args = _strip_godot_prefix(args, "project", "add-input-action")
        action = params.get("action") or (args[0] if args else "")
        return " ".join(base + ["project", "add-input-action", _quote(action)]) if action else None
    if tool_name == "godot_project_add_input_key":
        args = _strip_godot_prefix(args, "project", "add-input-key")
        action = params.get("action") or (args[0] if args else "")
        key = params.get("key") or (args[1] if len(args) > 1 else "")
        return " ".join(base + ["project", "add-input-key", _quote(action), _quote(key)]) if action and key else None

    if tool_name == "godot_scene_create":
        args = _strip_godot_prefix(args, "scene", "create")
        scene_path = _godot_rel_path(project, params.get("scene_path") or (args[0] if args else ""))
        if not scene_path:
            return None
        parts = base + ["scene", "create", _quote(scene_path)]
        _append_option(parts, "--root-type", params.get("root_type") or params.get("root-type"))
        _append_option(parts, "--root-name", params.get("root_name") or params.get("root-name"))
        return " ".join(parts)
    if tool_name == "godot_scene_read":
        args = _strip_godot_prefix(args, "scene", "read")
        scene_path = _godot_rel_path(project, params.get("scene_path") or params.get("scene") or (args[0] if args else ""))
        return " ".join(base + ["scene", "read", _quote(scene_path)]) if scene_path else None
    if tool_name == "godot_scene_add_node":
        args = _strip_godot_prefix(args, "scene", "add-node")
        scene_path = _godot_rel_path(project, params.get("scene_path") or params.get("scene") or (args[0] if args else ""))
        node_name = params.get("node_name") or params.get("name")
        node_type = params.get("node_type") or params.get("type")
        if not scene_path or not node_name or not node_type:
            return None
        parts = base + ["scene", "add-node", _quote(scene_path), "--name", _quote(node_name), "--type", _quote(node_type)]
        _append_option(parts, "--parent", params.get("parent"))
        return " ".join(parts)
    if tool_name == "godot_scene_set_property":
        args = _strip_godot_prefix(args, "scene", "set-property")
        scene_path = _godot_rel_path(project, params.get("scene_path") or params.get("scene") or (args[0] if args else ""))
        node_name = params.get("node_name") or params.get("node")
        prop = params.get("property_name") or params.get("property")
        value = params.get("value") if params.get("value") is not None else (args[1] if len(args) > 1 else "")
        if not scene_path or not node_name or not prop:
            return None
        return " ".join(base + ["scene", "set-property", _quote(scene_path), "--node", _quote(node_name), "--property", _quote(prop), "--value", _quote(value)])
    if tool_name == "godot_scene_set_control_layout":
        args = _strip_godot_prefix(args, "scene", "set-control-layout")
        scene_path = _godot_rel_path(project, params.get("scene_path") or params.get("scene") or (args[0] if args else ""))
        node_name = params.get("node_name") or params.get("node")
        if not scene_path or not node_name:
            return None
        parts = base + ["scene", "set-control-layout", _quote(scene_path), "--node", _quote(node_name)]
        for key in ("left", "top", "right", "bottom"):
            _append_option(parts, f"--{key}", params.get(key))
        return " ".join(parts)

    if tool_name in {"godot_script_run", "godot_script_validate", "godot_script_read", "godot_script_write", "godot_script_append"}:
        sub = tool_name.removeprefix("godot_script_").replace("_", "-")
        args = _strip_godot_prefix(args, "script", sub)
        script_path = _godot_rel_path(project, params.get("script_path") or params.get("script") or (args[0] if args else ""))
        if not script_path:
            return None
        parts = base + ["script", sub, _quote(script_path)]
        if sub in {"write", "append"}:
            content = params.get("content") or (args[1] if len(args) > 1 else "")
            parts.append(_quote(content))
        if sub == "run":
            parts.extend(["--timeout", _godot_timeout(params.get("timeout"))])
        return " ".join(parts)
    if tool_name == "godot_script_inline":
        args = _strip_godot_prefix(args, "script", "inline")
        code = params.get("gdscript_line") or params.get("code") or (args[0] if args else "")
        if not code:
            return None
        parts = base + ["script", "inline", _quote(code)]
        parts.extend(["--timeout", _godot_timeout(params.get("timeout"))])
        return " ".join(parts)

    if tool_name == "godot_export_presets":
        return " ".join(base + ["export", "presets"])
    if tool_name == "godot_export_build":
        args = _strip_godot_prefix(args, "export", "build")
        parts = base + ["export", "build"]
        preset = params.get("preset") or ""
        output = params.get("output_path") or params.get("output") or ""
        if args:
            if len(args) == 1 and not output:
                output = args[0]
            elif len(args) >= 2 and args[0] in {"--preset", "-p"}:
                preset = args[1]
                if len(args) > 2 and not output:
                    output = args[2]
            elif len(args) >= 2 and args[1] in {"--output", "-o"}:
                preset = args[0]
                if len(args) > 2 and not output:
                    output = args[2]
            elif len(args) >= 2 and args[0] not in {"--output", "--preset", "-o", "-p"} and not output:
                output = args[0]
        _append_option(parts, "--preset", preset)
        _append_option(parts, "--output", output)
        return " ".join(parts)

    usage = tool_def.get("usage")
    if not usage:
        return None
    replacements = {"project_dir": project}
    command = usage
    for key, value in {**params, **replacements}.items():
        if key == "_args":
            continue
        if key.endswith("_path") and key != "output_path":
            value = _godot_rel_path(project, value)
        command = command.replace("{" + key + "}", str(value))
    return re.sub(r"\{(\w+)\}", "", command).replace("cli-anything-godot", GODOT_CLI_BIN, 1)


def _expand_qgis_tool(
    tool_name: str,
    params: dict[str, Any],
    blend_file: str,
    tool_def: dict[str, Any],
) -> str | None:
    """Expand QGIS registry aliases into real cli-anything-qgis commands."""
    project = _qgis_project(params, blend_file)
    args = _qgis_args(params)

    base = [QGIS_CLI_BIN, "--json"]
    if tool_name not in {"qgis_export_presets", "qgis_process_list", "qgis_process_help"}:
        if project:
            base.extend(["--project", _quote(project)])
        if tool_name not in {"qgis_layer_list", "qgis_layer_info", "qgis_feature_list", "qgis_layout_list", "qgis_layout_info", "qgis_session_status", "qgis_session_history"}:
            base.insert(1, "--sync-gui")

    if tool_name in {"qgis_app_open", "qgis_project_open"}:
        target = project or (args[0] if args else "")
        return " ".join([QGIS_CLI_BIN, "--sync-gui", "--json", "project", "open", _quote(target)]) if target else None
    if tool_name == "qgis_project_info":
        return " ".join(base + ["project", "info"])
    if tool_name == "qgis_project_new":
        output_path = params.get("project_path") or params.get("o") or params.get("output") or params.get("output_project_path") or (args[0] if args else "")
        title = params.get("title") or ""
        crs = params.get("crs") or ""
        if not output_path:
            return None
        parts = [QGIS_CLI_BIN, "--sync-gui", "--json", "project", "new", "-o", _quote(output_path)]
        _append_option(parts, "--title", title)
        _append_option(parts, "--crs", crs)
        return " ".join(parts)
    if tool_name == "qgis_project_set_crs":
        crs = params.get("crs") or (args[0] if args else "")
        return " ".join(base + ["project", "set-crs", _quote(crs)]) if crs else None
    if tool_name == "qgis_project_save":
        output_path = params.get("output_project_path") or params.get("output") or (args[0] if args else "")
        return " ".join(base + ["project", "save"] + ([_quote(output_path)] if output_path else []))

    if tool_name == "qgis_layer_list":
        return " ".join(base + ["layer", "list"])
    if tool_name == "qgis_layer_info":
        layer = params.get("layer_name") or params.get("layer") or (args[0] if args else "")
        return " ".join(base + ["layer", "info", _quote(layer)]) if layer else None
    if tool_name == "qgis_layer_remove":
        layer = params.get("layer_name") or params.get("layer") or (args[0] if args else "")
        return " ".join(base + ["layer", "remove", _quote(layer)]) if layer else None
    if tool_name == "qgis_layer_create_vector":
        args = _strip_qgis_prefix(args, "layer", "create-vector")
        layer = params.get("layer_name") or params.get("name") or (args[0] if args else "")
        geometry = params.get("geometry") or (args[1] if len(args) > 1 else "")
        if not layer or not geometry:
            return None
        parts = base + ["layer", "create-vector", "--name", _quote(layer), "--geometry", _quote(geometry)]
        _append_option(parts, "--crs", params.get("crs"))
        fields = params.get("field") or params.get("fields") or params.get("field_specs")
        if isinstance(fields, str) and ";" in fields:
            fields = [item.strip() for item in fields.split(";") if item.strip()]
        elif fields and not isinstance(fields, list):
            fields = [fields]
        for field in fields or []:
            parts.extend(["--field", _quote(field)])
        return " ".join(parts)
    if tool_name == "qgis_layer_style_simple":
        layer = params.get("layer_name") or params.get("layer") or (args[0] if args else "")
        if not layer:
            return None
        parts = base + ["layer", "style-simple", "--layer", _quote(layer)]
        _append_option(parts, "--color", params.get("color"))
        _append_option(parts, "--size", params.get("size"))
        _append_option(parts, "--shape", params.get("shape"))
        return " ".join(parts)
    if tool_name == "qgis_layer_style_graduated":
        layer = params.get("layer_name") or params.get("layer") or (args[0] if args else "")
        field = params.get("field") or (args[1] if len(args) > 1 else "")
        if not layer or not field:
            return None
        parts = base + ["layer", "style-graduated", "--layer", _quote(layer), "--field", _quote(field)]
        _append_option(parts, "--classes", params.get("classes"))
        _append_option(parts, "--ramp", params.get("ramp"))
        return " ".join(parts)
    if tool_name == "qgis_layer_style_categorized":
        layer = params.get("layer_name") or params.get("layer") or (args[0] if args else "")
        field = params.get("field") or (args[1] if len(args) > 1 else "")
        if not layer or not field:
            return None
        parts = base + ["layer", "style-categorized", "--layer", _quote(layer), "--field", _quote(field)]
        _append_option(parts, "--ramp", params.get("ramp"))
        return " ".join(parts)
    if tool_name == "qgis_layer_label_simple":
        layer = params.get("layer_name") or params.get("layer") or (args[0] if args else "")
        field = params.get("field") or (args[1] if len(args) > 1 else "")
        if not layer or not field:
            return None
        parts = base + ["layer", "label-simple", "--layer", _quote(layer), "--field", _quote(field)]
        _append_option(parts, "--font-size", params.get("font_size") or params.get("font-size"))
        _append_option(parts, "--placement", params.get("placement"))
        _append_option(parts, "--distance", params.get("distance") or params.get("distance_mm"))
        if str(params.get("bold", "")).lower() in {"1", "true", "yes", "on"}:
            parts.append("--bold")
        return " ".join(parts)
    if tool_name == "qgis_layer_filter_attribute":
        layer = params.get("layer_name") or params.get("layer") or (args[0] if args else "")
        field = params.get("field") or (args[1] if len(args) > 1 else "")
        value = params.get("value") or (args[2] if len(args) > 2 else "")
        return _qgis_filter_attribute_shell(project, layer, field, value)
    if tool_name == "qgis_layout_sync_extent":
        layout = params.get("layout_name") or params.get("layout") or (args[0] if args else "")
        return _qgis_layout_sync_extent_shell(project, layout)

    if tool_name == "qgis_process_list":
        return " ".join([QGIS_CLI_BIN, "--json", "process", "list"])
    if tool_name == "qgis_process_help":
        algorithm_id = params.get("algorithm_id") or (args[0] if args else "")
        return " ".join([QGIS_CLI_BIN, "--json", "process", "help", _quote(algorithm_id)]) if algorithm_id else None
    if tool_name == "qgis_process_run":
        algorithm_id = params.get("algorithm_id") or (args[0] if args else "")
        if not algorithm_id:
            return None
        exclude = {"algorithm_id", "project_path", "project", "path"}
        if args:
            exclude.add(args[0])
        return " ".join(base + ["process", "run", _quote(algorithm_id)] + _qgis_param_args(params, exclude))

    usage = tool_def.get("usage")
    if not usage:
        return None
    replacements = {
        "project_path": project,
        "field_args": " ".join(_qgis_flag_args(params, {"project_path", "project", "path"})),
        "attr_args": " ".join(_qgis_flag_args(params, {"project_path", "project", "path"})),
        "param_args": " ".join(_qgis_param_args(params, {"project_path", "project", "path", "algorithm_id"})),
        "bold_arg": "--bold" if str(params.get("bold", "")).lower() in {"1", "true", "yes", "on"} else "",
    }
    command = usage
    for key, value in {**params, **replacements}.items():
        if key == "_args":
            continue
        command = command.replace("{" + key + "}", str(value))
    return re.sub(r"\{(\w+)\}", "", command).replace("cli-anything-qgis", QGIS_CLI_BIN, 1)


def _expand_kdenlive_tool(tool_name: str, params: dict[str, Any], blend_file: str) -> str | None:
    """Expand Kdenlive registry aliases into real cli-anything commands."""
    project = _kdenlive_project(params, blend_file)
    args = _kdenlive_args(params)
    base = [KDENLIVE_CLI_BIN, "--json"]
    if project and tool_name != "kdenlive_project_profiles":
        base.extend(["--project", _quote(project)])

    if tool_name == "kdenlive_project_profiles":
        return " ".join([KDENLIVE_CLI_BIN, "--json", "project", "profiles"])
    if tool_name == "kdenlive_project_info":
        return " ".join(base + ["project", "info"])
    if tool_name == "kdenlive_project_json":
        return " ".join(base + ["project", "json"])
    if tool_name == "kdenlive_project_save":
        path = params.get("path") or (args[0] if args else "")
        return " ".join(base + ["project", "save"] + ([_quote(path)] if path else []))

    if tool_name == "kdenlive_bin_import":
        source = params.get("source") or (args[0] if args else "")
        if not source:
            return None
        parts = base + ["bin", "import", _quote(source)]
        _append_option(parts, "--name", params.get("name"))
        _append_option(parts, "--duration", params.get("duration"))
        _append_option(parts, "--type", params.get("type"))
        return " ".join(parts)
    if tool_name == "kdenlive_bin_list":
        return " ".join(base + ["bin", "list"])
    if tool_name == "kdenlive_bin_get":
        clip_id = params.get("clip_id") or params.get("id") or (args[0] if args else "")
        return " ".join(base + ["bin", "get", _quote(clip_id)]) if clip_id else None

    if tool_name == "kdenlive_timeline_add_track":
        parts = base + ["timeline", "add-track"]
        _append_option(parts, "--name", params.get("name"))
        _append_option(parts, "--type", params.get("type"))
        return " ".join(parts)
    if tool_name == "kdenlive_timeline_add_clip":
        track = params.get("track_id") or params.get("track") or (args[0] if args else "")
        clip = params.get("clip_id") or params.get("clip") or (args[1] if len(args) > 1 else "")
        if track == "" or not clip:
            return None
        parts = base + ["timeline", "add-clip", _quote(track), _quote(clip)]
        _append_option(parts, "--position", params.get("position"))
        _append_option(parts, "--in", params.get("in"))
        _append_option(parts, "--out", params.get("out"))
        return " ".join(parts)
    if tool_name == "kdenlive_timeline_remove_clip":
        track = params.get("track_id") or params.get("track") or (args[0] if args else "")
        idx = params.get("clip_index") or params.get("index") or (args[1] if len(args) > 1 else "")
        return " ".join(base + ["timeline", "remove-clip", _quote(track), _quote(idx)]) if track != "" and idx != "" else None
    if tool_name == "kdenlive_timeline_trim":
        track = params.get("track_id") or params.get("track") or (args[0] if args else "")
        idx = params.get("clip_index") or params.get("index") or (args[1] if len(args) > 1 else "")
        if track == "" or idx == "":
            return None
        parts = base + ["timeline", "trim", _quote(track), _quote(idx)]
        _append_option(parts, "--in", params.get("in"))
        _append_option(parts, "--out", params.get("out"))
        return " ".join(parts)
    if tool_name == "kdenlive_timeline_split":
        track = params.get("track_id") or params.get("track") or (args[0] if args else "")
        idx = params.get("clip_index") or params.get("index") or (args[1] if len(args) > 1 else "")
        seconds = params.get("seconds") or params.get("time") or (args[2] if len(args) > 2 else "")
        return " ".join(base + ["timeline", "split", _quote(track), _quote(idx), _quote(seconds)]) if track != "" and idx != "" and seconds != "" else None
    if tool_name == "kdenlive_timeline_move":
        track = params.get("track_id") or params.get("track") or (args[0] if args else "")
        idx = params.get("clip_index") or params.get("index") or (args[1] if len(args) > 1 else "")
        seconds = params.get("seconds") or params.get("position") or (args[2] if len(args) > 2 else "")
        return " ".join(base + ["timeline", "move", _quote(track), _quote(idx), _quote(seconds)]) if track != "" and idx != "" and seconds != "" else None
    if tool_name == "kdenlive_timeline_list":
        return " ".join(base + ["timeline", "list"])

    if tool_name == "kdenlive_filter_add":
        track = params.get("track_id") or params.get("track") or (args[0] if args else "")
        idx = params.get("clip_index") or params.get("index") or (args[1] if len(args) > 1 else "")
        name = params.get("filter_name") or params.get("name") or (args[2] if len(args) > 2 else "")
        if track == "" or idx == "" or not name:
            return None
        parts = base + ["filter", "add", _quote(track), _quote(idx), _quote(name)]
        param_values = params.get("param")
        if param_values:
            values = param_values if isinstance(param_values, list) else [param_values]
            for value in values:
                _append_option(parts, "--param", value)
        return " ".join(parts)
    if tool_name == "kdenlive_filter_set":
        track = params.get("track_id") or params.get("track") or (args[0] if args else "")
        idx = params.get("clip_index") or params.get("clip") or (args[1] if len(args) > 1 else "")
        filter_idx = params.get("filter_index") or params.get("filter") or (args[2] if len(args) > 2 else "")
        param_name = params.get("param_name") or params.get("name") or (args[3] if len(args) > 3 else "")
        value = params.get("value") or (args[4] if len(args) > 4 else "")
        return " ".join(base + ["filter", "set", _quote(track), _quote(idx), _quote(filter_idx), _quote(param_name), _quote(value)]) if track != "" and idx != "" and filter_idx != "" and param_name and value != "" else None
    if tool_name == "kdenlive_filter_list":
        track = params.get("track_id") or params.get("track") or (args[0] if args else "")
        idx = params.get("clip_index") or params.get("index") or (args[1] if len(args) > 1 else "")
        return " ".join(base + ["filter", "list", _quote(track), _quote(idx)]) if track != "" and idx != "" else None
    if tool_name == "kdenlive_filter_available":
        parts = base + ["filter", "available"]
        _append_option(parts, "--category", params.get("category"))
        return " ".join(parts)

    if tool_name == "kdenlive_transition_add":
        transition = params.get("type") or (args[0] if args else "")
        track_a = params.get("track_a") or (args[1] if len(args) > 1 else "")
        track_b = params.get("track_b") or (args[2] if len(args) > 2 else "")
        if not transition or track_a == "" or track_b == "":
            return None
        parts = base + ["transition", "add", _quote(transition), _quote(track_a), _quote(track_b)]
        _append_option(parts, "--position", params.get("position"))
        _append_option(parts, "--duration", params.get("duration"))
        param_values = params.get("param")
        if param_values:
            values = param_values if isinstance(param_values, list) else [param_values]
            for value in values:
                _append_option(parts, "--param", value)
        return " ".join(parts)
    if tool_name == "kdenlive_transition_set":
        transition_id = params.get("transition_id") or params.get("id") or (args[0] if args else "")
        param_name = params.get("param_name") or params.get("name") or (args[1] if len(args) > 1 else "")
        value = params.get("value") or (args[2] if len(args) > 2 else "")
        return " ".join(base + ["transition", "set", _quote(transition_id), _quote(param_name), _quote(value)]) if transition_id and param_name and value != "" else None
    if tool_name == "kdenlive_transition_list":
        return " ".join(base + ["transition", "list"])

    if tool_name == "kdenlive_guide_add":
        seconds = params.get("seconds") or params.get("time") or (args[0] if args else "")
        if seconds == "":
            return None
        parts = base + ["guide", "add", _quote(seconds)]
        _append_option(parts, "--label", params.get("label"))
        _append_option(parts, "--type", params.get("type"))
        _append_option(parts, "--comment", params.get("comment"))
        return " ".join(parts)
    if tool_name == "kdenlive_guide_list":
        return " ".join(base + ["guide", "list"])

    if tool_name == "kdenlive_export_xml":
        output = params.get("o") or params.get("output") or params.get("output_path") or (args[0] if args else "")
        if output in {"-o", "--output", "--output-path"} and len(args) > 1:
            output = args[1]
        elif isinstance(output, str) and output.startswith("-o="):
            output = output.split("=", 1)[1]
        return " ".join(base + ["export", "xml", "-o", _quote(output)]) if output else None
    if tool_name == "kdenlive_export_presets":
        return " ".join(base + ["export", "presets"])
    if tool_name == "kdenlive_session_status":
        return " ".join(base + ["session", "status"])
    if tool_name == "kdenlive_session_undo":
        return " ".join(base + ["session", "undo"])
    if tool_name == "kdenlive_session_redo":
        return " ".join(base + ["session", "redo"])
    if tool_name == "kdenlive_session_history":
        return " ".join(base + ["session", "history"])
    return None


def _expand_libreoffice_tool(tool_name: str, params: dict[str, Any], blend_file: str) -> str | None:
    """Expand LibreOffice registry aliases into real cli-anything commands.

    The `--project` value is the current ODT/ODS/ODP file path. The CLI also
    still supports legacy .lo-cli.json projects, but rollout should pass the
    seed document path here.
    """
    project = _lo_project(params, blend_file)
    if not project:
        return None
    base = [LIBREOFFICE_CLI_BIN, "--json", "--project", _quote(project)]
    args = _lo_args(params)

    if tool_name == "libreoffice_document_save":
        parts = base + ["document", "save"]
        save_path = params.get("path") or (args[0] if args else "")
        if save_path:
            parts.append(_quote(save_path))
        return " ".join(parts)
    if tool_name == "libreoffice_document_info":
        return " ".join(base + ["document", "info"])

    if tool_name == "libreoffice_writer_list":
        return " ".join(base + ["writer", "list"])
    if tool_name == "libreoffice_writer_add_paragraph":
        parts = base + ["writer", "add-paragraph"]
        _append_option(parts, "--text", params.get("text") or (args[0] if args else ""))
        _append_option(parts, "--position", params.get("position"))
        _append_option(parts, "--font-size", params.get("font-size") or params.get("font_size"))
        if str(params.get("bold", "")).lower() == "true":
            parts.append("--bold")
        if str(params.get("italic", "")).lower() == "true":
            parts.append("--italic")
        _append_option(parts, "--alignment", params.get("alignment"))
        return " ".join(parts)
    if tool_name == "libreoffice_writer_add_heading":
        parts = base + ["writer", "add-heading"]
        _append_option(parts, "--text", params.get("text") or (args[0] if args else ""))
        _append_option(parts, "--level", params.get("level"))
        _append_option(parts, "--position", params.get("position"))
        return " ".join(parts)
    if tool_name == "libreoffice_writer_add_list":
        parts = base + ["writer", "add-list"]
        items = params.get("items")
        item_values = items if isinstance(items, list) else ([items] if items else args)
        for item in item_values:
            _append_option(parts, "--items", item)
        _append_option(parts, "--style", params.get("style"))
        _append_option(parts, "--position", params.get("position"))
        return " ".join(parts)
    if tool_name == "libreoffice_writer_add_table":
        parts = base + ["writer", "add-table"]
        _append_option(parts, "--rows", params.get("rows"))
        _append_option(parts, "--cols", params.get("cols"))
        _append_option(parts, "--position", params.get("position"))
        return " ".join(parts)
    if tool_name == "libreoffice_writer_table_list":
        return " ".join(base + ["writer", "table-list"])
    if tool_name == "libreoffice_writer_table_insert_row":
        table_index = params.get("table_index") or params.get("table-index") or (args[0] if args else "")
        if table_index == "":
            return None
        parts = base + ["writer", "table-insert-row", _quote(table_index)]
        _append_option(parts, "--after-row", params.get("after-row") or params.get("after_row"))
        values = params.get("value")
        if values is None:
            values = params.get("values")
        value_items = values if isinstance(values, list) else ([values] if values is not None else args[1:])
        for value in value_items:
            _append_option(parts, "--value", value)
        return " ".join(parts)
    if tool_name == "libreoffice_writer_table_set_cell":
        table_index = params.get("table_index") or params.get("table-index") or (args[0] if args else "")
        row = params.get("row") or (args[1] if len(args) > 1 else "")
        col = params.get("col") or params.get("column") or (args[2] if len(args) > 2 else "")
        text = params.get("text") or params.get("value") or (args[3] if len(args) > 3 else "")
        if table_index == "" or row == "" or col == "" or text == "":
            return None
        return " ".join(base + ["writer", "table-set-cell", _quote(table_index), _quote(row), _quote(col), _quote(text)])
    if tool_name == "libreoffice_writer_table_set_row_background":
        table_index = params.get("table_index") or params.get("table-index") or (args[0] if args else "")
        row = params.get("row") or (args[1] if len(args) > 1 else "")
        color = params.get("color") or params.get("background") or (args[2] if len(args) > 2 else "")
        if table_index == "" or row == "" or color == "":
            return None
        return " ".join(base + ["writer", "table-set-row-background", _quote(table_index), _quote(row), "--color", _quote(color)])
    if tool_name == "libreoffice_writer_add_page_break":
        parts = base + ["writer", "add-page-break"]
        _append_option(parts, "--position", params.get("position"))
        return " ".join(parts)
    if tool_name == "libreoffice_writer_remove":
        idx = params.get("index") or (args[0] if args else "")
        return " ".join(base + ["writer", "remove", _quote(idx)]) if idx != "" else None
    if tool_name == "libreoffice_writer_set_text":
        idx = params.get("index") or (args[0] if args else "")
        text = params.get("text") or (args[1] if len(args) > 1 else "")
        return " ".join(base + ["writer", "set-text", _quote(idx), _quote(text)]) if idx != "" else None

    if tool_name == "libreoffice_calc_list_sheets":
        return " ".join(base + ["calc", "list-sheets"])
    if tool_name == "libreoffice_calc_get_cell":
        ref = params.get("ref") or params.get("cell") or (args[0] if args else "")
        if not ref:
            return None
        parts = base + ["calc", "get-cell", _quote(ref)]
        _append_option(parts, "--sheet", params.get("sheet"))
        return " ".join(parts)
    if tool_name == "libreoffice_calc_set_cell":
        ref = params.get("ref") or params.get("cell") or (args[0] if args else "")
        value = params.get("value") or (args[1] if len(args) > 1 else "")
        if not ref or value == "":
            return None
        parts = base + ["calc", "set-cell", _quote(ref), _quote(value)]
        _append_option(parts, "--type", params.get("type"))
        _append_option(parts, "--sheet", params.get("sheet"))
        _append_option(parts, "--formula", params.get("formula"))
        return " ".join(parts)
    if tool_name == "libreoffice_calc_add_sheet":
        name = params.get("name") or (args[0] if args else "")
        if not name:
            return None
        parts = base + ["calc", "add-sheet", "--name", _quote(name)]
        return " ".join(parts)
    if tool_name == "libreoffice_calc_remove_sheet":
        idx = params.get("index") or params.get("sheet") or (args[0] if args else "")
        return " ".join(base + ["calc", "remove-sheet", _quote(idx)]) if idx != "" else None
    if tool_name == "libreoffice_calc_rename_sheet":
        idx = params.get("index") or params.get("sheet") or (args[0] if args else "")
        name = params.get("name") or (args[1] if len(args) > 1 else "")
        return " ".join(base + ["calc", "rename-sheet", _quote(idx), _quote(name)]) if idx != "" and name else None

    if tool_name == "libreoffice_style_list":
        return " ".join(base + ["style", "list"])
    if tool_name == "libreoffice_style_create":
        name = params.get("name") or (args[0] if args else "")
        if not name:
            return None
        parts = base + ["style", "create", _quote(name)]
        _append_option(parts, "--family", params.get("family"))
        _append_option(parts, "--parent", params.get("parent"))
        for key, value in params.items():
            if key.startswith("prop."):
                _append_option(parts, "--prop", f"{key[5:]}={value}")
        return " ".join(parts)
    if tool_name == "libreoffice_style_apply":
        style_name = params.get("style_name") or (args[0] if args else "")
        idx = params.get("content_index") or (args[1] if len(args) > 1 else "")
        return " ".join(base + ["style", "apply", _quote(style_name), _quote(idx)]) if style_name and idx != "" else None
    if tool_name == "libreoffice_style_modify":
        name = params.get("name") or (args[0] if args else "")
        if not name:
            return None
        parts = base + ["style", "modify", _quote(name)]
        for key, value in params.items():
            if key.startswith("prop."):
                _append_option(parts, "--prop", f"{key[5:]}={value}")
        return " ".join(parts)
    if tool_name == "libreoffice_style_remove":
        name = params.get("name") or (args[0] if args else "")
        return " ".join(base + ["style", "remove", _quote(name)]) if name else None

    if tool_name == "libreoffice_export_presets":
        return " ".join([LIBREOFFICE_CLI_BIN, "--json", "export", "presets"])
    if tool_name == "libreoffice_export_preset_info":
        name = params.get("name") or (args[0] if args else "")
        return " ".join([LIBREOFFICE_CLI_BIN, "--json", "export", "preset-info", _quote(name)]) if name else None
    if tool_name == "libreoffice_export_render":
        output_path = params.get("output_path") or params.get("output") or (args[0] if args else "")
        if not output_path:
            return None
        parts = base + ["export", "render", _quote(output_path)]
        _append_option(parts, "--preset", params.get("preset"))
        if str(params.get("overwrite", "")).lower() == "true" or params.get("overwrite") is True:
            parts.append("--overwrite")
        return " ".join(parts)

    return None


def _format_usage_for_prompt(usage: str) -> str:
    if usage.startswith("cli-anything-drawio "):
        return usage.replace("cli-anything-drawio", DRAWIO_CLI_BIN, 1)
    if usage.startswith("cli-anything-libreoffice "):
        return usage.replace("cli-anything-libreoffice", LIBREOFFICE_CLI_BIN, 1)
    if usage.startswith("cli-anything-kdenlive "):
        return usage.replace("cli-anything-kdenlive", KDENLIVE_CLI_BIN, 1)
    return usage


def format_tools_for_agent_prompt(tools: list[dict] | None = None) -> str:
    """Format tool list for the rollout agent's system prompt."""
    tools = tools or BLENDER_CLI_TOOLS
    lines = []
    for t in tools:
        lines.append(f"- **{t['name']}**: {t['description']}")
        lines.append(f"  usage: `{_format_usage_for_prompt(t['usage'])}`")
    return "\n".join(lines)


def format_tools_for_synthesis_prompt(tools: list[dict] | None = None) -> str:
    """Format tool list for the task synthesis prompt."""
    tools = tools or BLENDER_CLI_TOOLS
    lines = []
    for t in tools:
        family = t.get("family", "cli")
        lines.append(f"### {t['name']} ({family})")
        lines.append(f"{t['description']}")
        lines.append(f"Usage: `{_format_usage_for_prompt(t['usage'])}`")
        bpy_template = t.get("bpy_template")
        if bpy_template:
            lines.append(f"bpy code:\n```python\n{bpy_template}\n```")
        lines.append("")
    return "\n".join(lines)


def format_tools_short(tools: list[dict] | None = None) -> str:
    """Compact one-line-per-tool format for guidance."""
    tools = tools or BLENDER_CLI_TOOLS
    lines = []
    for t in tools:
        lines.append(f"{t['name']}: {t['description']}  |  {t['usage']}")
    return "\n".join(lines)
