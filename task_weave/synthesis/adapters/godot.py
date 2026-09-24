"""Godot application adapter for file-based synthesis on the GMQ overlay."""

from __future__ import annotations

import json
import shlex
import tarfile
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.seed_manifest import SeedRecord


GODOT_SYNTHESIS_PROMPT = """\
You are designing a file-based desktop GUI benchmark task for Godot 3.

You are given a specific Godot project seed, screenshots from exploring it in
the Godot editor, and a tool chain that the task should naturally require.
Generate ONE complete task package as JSON.

Requirements:
1. Ground the task in the exact opened project and its visible scenes/scripts.
2. The instruction must describe the final outcome, not click-by-click steps.
3. Prefer persistent edits to `.tscn`, `.gd`, `project.godot`, or project assets.
4. Any CLI command in `task_guidance` must be copied exactly from the Available
   CLI tools usage patterns with only placeholder values filled in. Do not add
   unsupported flags or subcommands. In particular, never use `--recursive`,
   `--raw`, `scene save`, `scene remove-node`, `godot_scene_read`,
   `godot_scene_add_node`, `godot_scene_set_property`, or other registry names
   as shell commands.
5. Use only scene paths, script paths, resource paths, node names, and project
   setting keys that are present in the current seed metadata/screenshots or
   explicitly created earlier in the same task. Do not invent generic nodes,
   autoloads, exports, or scripts unless they are grounded in this seed.
6. Keep task complexity close to the required tool chain. A scene/property edit
   should normally need one edit command plus one save/sync/export command if
   applicable; do not add unrelated GUI navigation, diagnostics, or export goals.
7. If CLI tools are used to edit files or reimport resources, task_guidance must
   remind the agent to reload/reopen the affected scene or script in the GUI.
8. The verifier must inspect persistent project files and the unchanged seed
   should score 0.0 or near 0.0.
9. `result_vm_path` should point to the project directory unless the task edits
   exactly one file.

Return ONLY one JSON block with the usual file_based_synthesis task fields.
"""


GODOT_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "godot_engine_version": ("version", "engine"),
    "godot_engine_status": ("status", "available", "binary"),
    "godot_editor_open": ("open", "editor", "project"),
    "godot_project_info": ("info", "metadata", "project"),
    "godot_project_scenes": ("scenes", "list"),
    "godot_project_scripts": ("scripts", "list"),
    "godot_project_resources": ("resources", "assets", "list"),
    "godot_project_reimport": ("reimport", "import", "resources", "refresh"),
    "godot_project_set_setting": ("project", "setting", "set"),
    "godot_project_add_input_action": ("input", "action", "add"),
    "godot_project_add_input_key": ("input", "key", "bind"),
    "godot_scene_create": ("scene", "create"),
    "godot_scene_read": ("scene", "read", "inspect"),
    "godot_scene_add_node": ("node", "add", "scene"),
    "godot_scene_set_property": ("node", "property", "set"),
    "godot_scene_set_control_layout": ("control", "layout", "margin", "set"),
    "godot_run_script": ("script", "run", "execute"),
    "godot_script_run": ("script", "run", "execute"),
    "godot_script_inline": ("script", "inline", "execute"),
    "godot_script_validate": ("script", "validate", "check"),
    "godot_script_read": ("script", "read", "inspect"),
    "godot_script_write": ("script", "write", "edit"),
    "godot_script_append": ("script", "append", "edit"),
    "godot_export_presets": ("export", "presets"),
    "godot_export_build": ("export", "build"),
    "godot_session": ("session", "repl", "interactive"),
}


@register_adapter
class GodotAdapter(AppAdapter):
    """Adapter for Godot 3 projects packaged as tarball seeds."""

    name = "godot"
    supported_formats = ["tgz", "tar.gz", "project.godot"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        meta: dict[str, Any] = {
            "introspection_source": "godot_project",
            "project_name": seed.metadata.get("project_name") or seed.seed_id,
        }
        path = Path(seed.local_path)
        members: list[str] = []
        if seed.format in {"tgz", "tar.gz"}:
            try:
                with tarfile.open(path, "r:gz") as tar:
                    members = [m.name for m in tar.getmembers() if m.isfile()]
            except Exception as exc:
                meta["error"] = str(exc)
        elif path.name == "project.godot":
            members = ["project.godot"]
            try:
                meta["project_godot_preview"] = path.read_text(encoding="utf-8", errors="ignore")[:4000]
            except Exception as exc:
                meta["error"] = str(exc)
        meta.update(
            {
                "file_count": len(members),
                "scene_files": [m for m in members if m.endswith(".tscn")][:50],
                "script_files": [m for m in members if m.endswith(".gd")][:50],
                "resource_files": [
                    m for m in members if Path(m).suffix.lower() in {".png", ".jpg", ".jpeg", ".ogg", ".wav", ".tres", ".res"}
                ][:50],
                "project_files": members[:100],
            }
        )
        (output_dir / f"{seed.seed_id}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return meta

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        source_name = Path(seed.local_path).name
        project_dir = f"/home/user/Desktop/{seed.seed_id}"
        return {
            "source_vm_path": f"/home/user/Documents/{source_name}",
            "launch_vm_path": project_dir,
            "project_vm_path": project_dir,
        }

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        ok = vm.upload_file(seed.local_path, paths["source_vm_path"])
        if not ok:
            raise RuntimeError(f"Failed to upload Godot seed: {seed.local_path}")
        if seed.format in {"tgz", "tar.gz"}:
            cmd = (
                f"rm -rf {shlex.quote(paths['project_vm_path'])} && "
                f"mkdir -p {shlex.quote(paths['project_vm_path'])} && "
                f"tar xzf {shlex.quote(paths['source_vm_path'])} "
                f"-C {shlex.quote(paths['project_vm_path'])}"
            )
        else:
            cmd = (
                f"rm -rf {shlex.quote(paths['project_vm_path'])} && "
                f"mkdir -p {shlex.quote(paths['project_vm_path'])} && "
                f"cp {shlex.quote(paths['source_vm_path'])} {shlex.quote(paths['project_vm_path'] + '/project.godot')}"
            )
        out = vm.shell(cmd, wait=1.0)
        if not out.get("ok"):
            raise RuntimeError(f"Failed to prepare Godot seed: {out.get('stderr', '')}")
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        project_dir = vm_paths["launch_vm_path"]
        quoted_project = shlex.quote(project_dir)
        return (
            "DISPLAY=:0 bash -lc "
            + shlex.quote(
                "if test -x /home/user/.local/bin/godot3; then "
                f"exec /home/user/.local/bin/godot3 --editor --path {quoted_project}; "
                "elif command -v godot3 >/dev/null 2>&1; then "
                f"exec godot3 --editor --path {quoted_project}; "
                "elif command -v godot >/dev/null 2>&1; then "
                f"exec godot --editor --path {quoted_project}; "
                "else echo 'Godot executable not found' >&2; exit 127; fi"
            )
            + " >/tmp/godot.log 2>&1 &"
        )

    def build_kill_cmd(self) -> str:
        return "pkill -9 -x godot3 2>/dev/null; pkill -9 -x godot 2>/dev/null; true"

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        return (
            f"Explore the Godot 3 project at {vm_paths['launch_vm_path']}. Focus on the "
            "scene tree, inspector properties, script editor, project settings, resource "
            "filesystem, and any visible 2D/UI nodes. If you edit files through CLI, reopen "
            "or reload the affected scene/script in the editor before judging the visible state."
        )

    def get_app_description(self) -> str:
        return (
            "Godot is a game editor for scenes, nodes, scripts, resources, and project settings. "
            "Useful benchmark tasks include editing scene node names/properties, adding UI labels "
            "or sprites, adjusting scripts, changing project metadata, and reimporting resources. "
            "The overlay provides Godot 3 as `godot3`; CLI file edits may not appear in the already "
            "open editor until the scene or script is explicitly reopened or reloaded."
        )

    def get_app_launch_wait(self) -> float:
        return 20.0

    def get_readiness_command(self) -> str | None:
        return "(pgrep -a godot3 || pgrep -a godot) >/dev/null && echo available"

    def get_exploration_goals(self):
        return [
            "gui_menus",
            {
                "name": "godot_scene_tree_and_inspector",
                "prompt": (
                    "Explore Godot's Scene tree and Inspector. Select visible nodes, inspect "
                    "transform/text/script properties, and identify reliable edit paths for node "
                    "names, labels, positions, and scripts."
                ),
            },
            {
                "name": "godot_filesystem_and_script_editor",
                "prompt": (
                    "Explore the FileSystem and script editor. Open .tscn and .gd files from the "
                    "seed project, inspect script text, and find how to save or reload file changes."
                ),
            },
            {
                "name": "godot_project_settings_and_import",
                "prompt": (
                    "Explore Project Settings, import/reimport prompts, scene open/reopen behavior, "
                    "and any dialogs that appear after external CLI file edits."
                ),
            },
        ]

    def get_cli_registry(self) -> list[dict[str, Any]]:
        cli_path = Path(__file__).resolve().parent.parent.parent / "tool_definitions" / "godot-cli.json"
        if not cli_path.exists():
            return []
        return json.loads(cli_path.read_text(encoding="utf-8"))

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **CRITICAL - Godot CLI/GUI sync:**\n"
            "  `godot3 --editor` opens the visible editor, but CLI edits to `.tscn`, `.gd`, "
            "`project.godot`, or assets are disk changes. The already-open Godot editor may "
            "continue showing the old scene/script. After any CLI file edit or resource import, "
            "return to the GUI and reload/reopen the affected scene or script, respond to any "
            "reload prompt, and visually confirm the node tree/inspector/script text shows the "
            "new state before finishing. Do not rely only on command success."
        )

    def get_synthesis_prompt(self) -> str:
        return GODOT_SYNTHESIS_PROMPT

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return GODOT_TOOL_SEMANTIC_TOKENS

    def validate_export_task(self, pkg: dict[str, Any]) -> list[str]:
        """Catch common hallucinated Godot commands before rollout."""
        errors: list[str] = []
        text = "\n".join(
            str(pkg.get(key) or "")
            for key in ("instruction", "task_guidance", "verifier_code")
        )
        forbidden = [
            "godot_scene_read",
            "godot_scene_add_node",
            "godot_scene_set_property",
            "godot_scene_set_control_layout",
            "scene remove-node",
            "scene save",
            "--recursive",
            "--raw",
        ]
        lowered = text.lower()
        for token in forbidden:
            if token.lower() in lowered:
                errors.append(
                    f"godot task uses unsupported CLI token {token!r}; use only exact cli-anything-godot usage patterns"
                )
        if "project set-setting" in lowered and " --section " not in lowered:
            errors.append("godot project set-setting commands must use KEY VALUE plus --section SECTION")
        return errors

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        archive_name = Path(seed.local_path).name
        pre_launch = []
        if seed.format in {"tgz", "tar.gz"}:
            pre_launch.append(
                f"rm -rf {paths['project_vm_path']} && mkdir -p {paths['project_vm_path']} && "
                f"tar xzf {paths['source_vm_path']} -C {paths['project_vm_path']}"
            )
        else:
            pre_launch.append(
                f"rm -rf {paths['project_vm_path']} && mkdir -p {paths['project_vm_path']} && "
                f"cp {paths['source_vm_path']} {paths['project_vm_path']}/project.godot"
            )
        return {
            "files_to_place": [{"resource_path": f"resources/{archive_name}", "path": paths["source_vm_path"]}],
            "app_launch": {
                "pre_launch": pre_launch,
                "command": ["godot3", "--editor", "--path", paths["launch_vm_path"]],
                "window_title": "Godot",
            },
        }

    def build_seed_resource_spec(self, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        return {
            "local_path": f"resources/{Path(seed.local_path).name}",
            "vm_path": paths["source_vm_path"],
            "launch_vm_path": paths["launch_vm_path"],
            "format": seed.format,
        }
