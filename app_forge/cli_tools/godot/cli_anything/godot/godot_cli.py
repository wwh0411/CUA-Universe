"""cli-anything-godot — Agent-native CLI for the Godot game engine.

Commands:
    project create/info/scenes/scripts/resources/reimport
    scene   create/read/add-node
    export  build/presets
    script  run/inline/validate
    engine  version/status
    session start (REPL mode)
"""

import json as json_mod
import os
import subprocess
import shlex
import sys
import time

import click

from cli_anything.godot.utils.godot_backend import (
    get_version,
    is_available,
    find_godot_binary,
    require_godot,
)


# ── Output helpers ─────────────────────────────────────────────────────

def _out(ctx, data: dict) -> None:
    """Print result as JSON or human-readable based on context."""
    if ctx.obj.get("json"):
        click.echo(json_mod.dumps(data, indent=2, ensure_ascii=False))
    else:
        status = data.get("status", "")
        if status == "error":
            click.secho(f"Error: {data.get('message', data.get('stderr', 'unknown'))}", fg="red")
            return
        for key, value in data.items():
            if key == "status":
                continue
            if isinstance(value, list):
                click.secho(f"{key} ({len(value)}):", fg="cyan", bold=True)
                for item in value:
                    if isinstance(item, dict):
                        parts = [f"{k}={v}" for k, v in item.items()]
                        click.echo(f"  - {', '.join(parts)}")
                    else:
                        click.echo(f"  - {item}")
            elif isinstance(value, dict):
                click.secho(f"{key}:", fg="cyan", bold=True)
                for k, v in value.items():
                    click.echo(f"  {k}: {v}")
            else:
                click.echo(f"{key}: {value}")


def _handle_error(func):
    """Decorator to catch RuntimeError and format output."""
    import functools

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except RuntimeError as e:
            ctx = click.get_current_context()
            _out(ctx, {"status": "error", "message": str(e)})
            if not ctx.obj.get("repl"):
                sys.exit(1)
    return wrapper


# ── Root CLI group ─────────────────────────────────────────────────────

@click.group(invoke_without_command=True)
@click.option("--json", "use_json", is_flag=True, help="Output JSON for agent consumption.")
@click.option("--project", "-p", "project", default=None, help="Path to Godot project directory.")
@click.option(
    "--sync-gui/--no-sync-gui",
    default=None,
    help="After write commands, open/focus the Godot editor so disk changes become visible.",
)
@click.option("--sync-wait", default=2.0, show_default=True, type=float, help="Seconds to wait after GUI sync.")
@click.pass_context
def cli(ctx, use_json, project, sync_gui, sync_wait):
    """cli-anything-godot — Agent-native CLI for the Godot game engine."""
    ctx.ensure_object(dict)
    ctx.obj["json"] = use_json
    ctx.obj["project"] = os.path.abspath(project) if project else None
    ctx.obj["repl"] = ctx.obj.get("repl", False)
    if sync_gui is None:
        sync_gui = os.environ.get("CLI_ANYTHING_SYNC_GUI", "").lower() in {"1", "true", "yes", "on"}
    ctx.obj["sync_gui"] = bool(sync_gui)
    ctx.obj["sync_wait"] = float(sync_wait)
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


def _get_project(ctx) -> str:
    """Resolve project path from context or cwd."""
    p = ctx.obj.get("project") or os.getcwd()
    return os.path.abspath(p)


def _sync_gui(ctx, project_path: str, reason: str, changed_path: str | None = None) -> dict:
    """Open/focus Godot editor after CLI disk edits so the GUI can observe them."""
    if not ctx.obj.get("sync_gui"):
        return {}
    if not os.environ.get("DISPLAY"):
        return {"gui_sync": {"status": "skipped", "reason": "DISPLAY is not set"}}

    wait = float(ctx.obj.get("sync_wait", 2.0))
    sync: dict = {
        "status": "attempted",
        "reason": reason,
        "project_path": os.path.abspath(project_path),
    }
    if changed_path:
        sync["changed_path"] = changed_path

    focused = _focus_window(["Godot"])
    if focused:
        sync["focused_existing_window"] = True
    else:
        try:
            binary = require_godot()
            subprocess.Popen(
                [binary, "--editor", "--path", os.path.abspath(project_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            sync["editor_open_command"] = " ".join(
                shlex.quote(part) for part in [binary, "--editor", "--path", os.path.abspath(project_path)]
            )
        except Exception as exc:
            sync["status"] = "error"
            sync["error"] = str(exc)
            return {"gui_sync": sync}
        _focus_window(["Godot"])
    if wait > 0:
        time.sleep(wait)
    sync["status"] = "ok"
    sync["note"] = (
        "Godot editor was opened/focused. If the editor prompts about external changes, accept reload; "
        "otherwise reopen the changed scene/script from the FileSystem dock."
    )
    return {"gui_sync": sync}


def _focus_window(title_tokens: list[str]) -> bool:
    """Best-effort X11 focus helper; harmless when wmctrl/xdotool are unavailable."""
    for token in title_tokens:
        try:
            result = subprocess.run(
                ["wmctrl", "-a", token],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            if result.returncode == 0:
                return True
        except Exception:
            pass
    return False


# ── Project commands ───────────────────────────────────────────────────

@cli.group()
@click.pass_context
def project(ctx):
    """Manage Godot projects — create, inspect, list assets."""
    pass


@project.command("create")
@click.argument("path")
@click.option("--name", default=None, help="Project display name.")
@click.pass_context
@_handle_error
def project_create(ctx, path, name):
    """Create a new Godot project at PATH."""
    from cli_anything.godot.core.project import create_project
    project_path = os.path.abspath(path)
    data = create_project(project_path, name)
    data.update(_sync_gui(ctx, project_path, "project create", "project.godot"))
    _out(ctx, data)


@project.command("info")
@click.pass_context
@_handle_error
def project_info(ctx):
    """Show project metadata from project.godot."""
    from cli_anything.godot.core.project import get_project_info
    _out(ctx, get_project_info(_get_project(ctx)))


@project.command("scenes")
@click.pass_context
@_handle_error
def project_scenes(ctx):
    """List all scene files (.tscn, .scn) in the project."""
    from cli_anything.godot.core.project import list_scenes
    _out(ctx, list_scenes(_get_project(ctx)))


@project.command("scripts")
@click.pass_context
@_handle_error
def project_scripts(ctx):
    """List all GDScript files (.gd) in the project."""
    from cli_anything.godot.core.project import list_scripts
    _out(ctx, list_scripts(_get_project(ctx)))


@project.command("resources")
@click.pass_context
@_handle_error
def project_resources(ctx):
    """List all resource files (.tres, .res) in the project."""
    from cli_anything.godot.core.project import list_resources
    _out(ctx, list_resources(_get_project(ctx)))


@project.command("reimport")
@click.pass_context
@_handle_error
def project_reimport(ctx):
    """Force re-import of all project resources via Godot."""
    from cli_anything.godot.core.project import reimport_project
    project_path = _get_project(ctx)
    data = reimport_project(project_path)
    data.update(_sync_gui(ctx, project_path, "project reimport"))
    _out(ctx, data)


@project.command("set-setting")
@click.argument("key")
@click.argument("value")
@click.option("--section", default="application", show_default=True, help="project.godot section.")
@click.pass_context
@_handle_error
def project_set_setting(ctx, key, value, section):
    """Set a project.godot setting."""
    from cli_anything.godot.core.project import set_project_setting
    project_path = _get_project(ctx)
    data = set_project_setting(project_path, key, value, section)
    data.update(_sync_gui(ctx, project_path, "project set-setting", "project.godot"))
    _out(ctx, data)


@project.command("add-input-action")
@click.argument("action")
@click.pass_context
@_handle_error
def project_add_input_action(ctx, action):
    """Add an input action entry to project.godot."""
    from cli_anything.godot.core.project import add_input_action
    project_path = _get_project(ctx)
    data = add_input_action(project_path, action)
    data.update(_sync_gui(ctx, project_path, "project add-input-action", "project.godot"))
    _out(ctx, data)


@project.command("add-input-key")
@click.argument("action")
@click.argument("key")
@click.pass_context
@_handle_error
def project_add_input_key(ctx, action, key):
    """Bind a keyboard key to an input action."""
    from cli_anything.godot.core.project import add_input_key
    project_path = _get_project(ctx)
    data = add_input_key(project_path, action, key)
    data.update(_sync_gui(ctx, project_path, "project add-input-key", "project.godot"))
    _out(ctx, data)


# ── Scene commands ─────────────────────────────────────────────────────

@cli.group()
@click.pass_context
def scene(ctx):
    """Create and inspect Godot scenes."""
    pass


@scene.command("create")
@click.argument("scene_path")
@click.option("--root-type", default="Node2D", help="Root node type (Node2D, Node3D, Control...).")
@click.option("--root-name", default=None, help="Root node name.")
@click.pass_context
@_handle_error
def scene_create(ctx, scene_path, root_type, root_name):
    """Create a new .tscn scene file at SCENE_PATH (relative to project)."""
    from cli_anything.godot.core.scene import create_scene
    project_path = _get_project(ctx)
    data = create_scene(project_path, scene_path, root_type, root_name)
    data.update(_sync_gui(ctx, project_path, "scene create", scene_path))
    _out(ctx, data)


@scene.command("read")
@click.argument("scene_path")
@click.pass_context
@_handle_error
def scene_read(ctx, scene_path):
    """Parse and display the node tree of a .tscn scene."""
    from cli_anything.godot.core.scene import read_scene
    _out(ctx, read_scene(_get_project(ctx), scene_path))


@scene.command("add-node")
@click.argument("scene_path")
@click.option("--name", "node_name", required=True, help="Name of the new node.")
@click.option("--type", "node_type", required=True, help="Node type (Sprite2D, Camera2D, etc.).")
@click.option("--parent", default=".", help="Parent node path (default: root).")
@click.pass_context
@_handle_error
def scene_add_node(ctx, scene_path, node_name, node_type, parent):
    """Add a child node to an existing scene."""
    from cli_anything.godot.core.scene import add_node
    project_path = _get_project(ctx)
    data = add_node(project_path, scene_path, node_name, node_type, parent)
    data.update(_sync_gui(ctx, project_path, "scene add-node", scene_path))
    _out(ctx, data)


@scene.command("set-property")
@click.argument("scene_path")
@click.option("--node", "node_name", required=True, help="Target node name.")
@click.option("--property", "property_name", required=True, help="Property name to set.")
@click.option("--value", required=True, help="Godot literal or plain string value.")
@click.pass_context
@_handle_error
def scene_set_property(ctx, scene_path, node_name, property_name, value):
    """Set or create a node property assignment in a .tscn scene."""
    from cli_anything.godot.core.scene import set_node_property
    project_path = _get_project(ctx)
    data = set_node_property(project_path, scene_path, node_name, property_name, value)
    data.update(_sync_gui(ctx, project_path, "scene set-property", scene_path))
    _out(ctx, data)


@scene.command("set-control-layout")
@click.argument("scene_path")
@click.option("--node", "node_name", required=True, help="Target Control node name.")
@click.option("--left", type=float, default=None, help="margin_left value.")
@click.option("--top", type=float, default=None, help="margin_top value.")
@click.option("--right", type=float, default=None, help="margin_right value.")
@click.option("--bottom", type=float, default=None, help="margin_bottom value.")
@click.pass_context
@_handle_error
def scene_set_control_layout(ctx, scene_path, node_name, left, top, right, bottom):
    """Set Control layout margin properties on a node."""
    from cli_anything.godot.core.scene import set_control_layout
    project_path = _get_project(ctx)
    data = set_control_layout(project_path, scene_path, node_name, left, top, right, bottom)
    data.update(_sync_gui(ctx, project_path, "scene set-control-layout", scene_path))
    _out(ctx, data)


# ── Export commands ────────────────────────────────────────────────────

@cli.group("export")
@click.pass_context
def export_group(ctx):
    """Export Godot projects to target platforms."""
    pass


@export_group.command("build")
@click.option("--preset", default=None, help="Export preset name. Omit to export all (Godot 4.3+).")
@click.option("--output", default=None, help="Output file path.")
@click.option("--debug", is_flag=True, help="Use debug export instead of release.")
@click.pass_context
@_handle_error
def export_build(ctx, preset, output, debug):
    """Build/export the project using configured presets."""
    from cli_anything.godot.core.export import export_project
    _out(ctx, export_project(_get_project(ctx), preset, output, debug))


@export_group.command("presets")
@click.pass_context
@_handle_error
def export_presets(ctx):
    """List configured export presets."""
    from cli_anything.godot.core.export import list_export_presets
    _out(ctx, list_export_presets(_get_project(ctx)))


# ── Script commands ────────────────────────────────────────────────────

@cli.group()
@click.pass_context
def script(ctx):
    """Run and validate GDScript files."""
    pass


@script.command("run")
@click.argument("script_path")
@click.option("--timeout", default=60, help="Execution timeout in seconds.")
@click.pass_context
@_handle_error
def script_run(ctx, script_path, timeout):
    """Execute a GDScript file in headless mode. Must extend SceneTree."""
    from cli_anything.godot.core.script import run_script
    project_path = _get_project(ctx)
    data = run_script(project_path, script_path, timeout)
    data.update(_sync_gui(ctx, project_path, "script run", script_path))
    _out(ctx, data)


@script.command("inline")
@click.argument("code")
@click.option("--timeout", default=60, help="Execution timeout in seconds.")
@click.pass_context
@_handle_error
def script_inline(ctx, code, timeout):
    """Run inline GDScript code (wrapped in SceneTree._init).

    Security: The provided code is written to a temp file and executed via
    Godot subprocess. Only use with trusted input.
    """
    from cli_anything.godot.core.script import run_inline
    project_path = _get_project(ctx)
    data = run_inline(project_path, code, timeout)
    data.update(_sync_gui(ctx, project_path, "script inline"))
    _out(ctx, data)


@script.command("validate")
@click.argument("script_path")
@click.pass_context
@_handle_error
def script_validate(ctx, script_path):
    """Validate GDScript syntax without executing."""
    from cli_anything.godot.core.script import validate_script
    _out(ctx, validate_script(_get_project(ctx), script_path))


@script.command("read")
@click.argument("script_path")
@click.pass_context
@_handle_error
def script_read(ctx, script_path):
    """Read a GDScript file."""
    from cli_anything.godot.core.script import read_script
    _out(ctx, read_script(_get_project(ctx), script_path))


@script.command("write")
@click.argument("script_path")
@click.argument("content")
@click.pass_context
@_handle_error
def script_write(ctx, script_path, content):
    """Write a GDScript file."""
    from cli_anything.godot.core.script import write_script
    project_path = _get_project(ctx)
    data = write_script(project_path, script_path, content)
    data.update(_sync_gui(ctx, project_path, "script write", script_path))
    _out(ctx, data)


@script.command("append")
@click.argument("script_path")
@click.argument("content")
@click.pass_context
@_handle_error
def script_append(ctx, script_path, content):
    """Append text to a GDScript file."""
    from cli_anything.godot.core.script import append_script
    project_path = _get_project(ctx)
    data = append_script(project_path, script_path, content)
    data.update(_sync_gui(ctx, project_path, "script append", script_path))
    _out(ctx, data)


# ── Engine commands ────────────────────────────────────────────────────

@cli.group()
@click.pass_context
def engine(ctx):
    """Godot engine info — version, status."""
    pass


@engine.command("version")
@click.pass_context
@_handle_error
def engine_version(ctx):
    """Show Godot engine version."""
    _out(ctx, get_version())


@engine.command("status")
@click.pass_context
@_handle_error
def engine_status(ctx):
    """Check if Godot binary is available."""
    available = is_available()
    binary = find_godot_binary()
    _out(ctx, {
        "status": "ok",
        "available": available,
        "binary": binary or "not found",
    })


# ── REPL session ───────────────────────────────────────────────────────

@cli.command()
@click.pass_context
def session(ctx):
    """Start an interactive REPL session."""
    ctx.obj["repl"] = True

    try:
        from cli_anything.godot.utils.repl_skin import ReplSkin
        skin = ReplSkin("godot", version="1.0.0")
        skin.print_banner()
    except ImportError:
        skin = None
        click.secho("cli-anything-godot REPL", fg="green", bold=True)
        click.echo("Type 'help' for commands, 'exit' to quit.\n")

    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import InMemoryHistory

    prompt_session = PromptSession(history=InMemoryHistory())
    project_path = ctx.obj.get("project")
    project_name = os.path.basename(project_path) if project_path else "no-project"

    while True:
        try:
            if skin:
                prompt_text = skin.prompt(project_name=project_name, modified=False)
            else:
                prompt_text = f"godot ({project_name})> "

            line = prompt_session.prompt(prompt_text)
            line = line.strip()
            if not line:
                continue
            if line in ("exit", "quit", "q"):
                break
            if line == "help":
                click.echo(cli.get_help(click.Context(cli)))
                continue

            try:
                args = shlex.split(line)
            except ValueError as e:
                click.secho(f"Parse error: {e}", fg="red")
                continue

            try:
                cli.main(args=args, standalone_mode=False, obj=ctx.obj)
            except SystemExit:
                pass
            except click.exceptions.UsageError as e:
                click.secho(str(e), fg="red")

        except KeyboardInterrupt:
            continue
        except EOFError:
            break

    if skin:
        skin.print_goodbye()
    else:
        click.echo("Goodbye.")


# ── Entry point ────────────────────────────────────────────────────────

def main():
    cli()


if __name__ == "__main__":
    main()
