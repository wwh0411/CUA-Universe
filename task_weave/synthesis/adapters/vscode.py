"""VS Code application adapter for file-based synthesis."""

from __future__ import annotations

import json
import shlex
import tarfile
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.seed_manifest import SeedRecord


VSCODE_SYNTHESIS_PROMPT = """\
You are designing a file-based desktop GUI benchmark task for Visual Studio Code.

You are given:
- a specific project tarball seed that will be extracted and opened in VS Code
- screenshots from exploring this project in VS Code
- a tool chain that the task should naturally require

Your job is to generate ONE complete task package as JSON.

Seed information:
SEED_INFO

Semantic summary:
SEED_SEMANTIC_SUMMARY

Application:
APP_DESCRIPTION

Tool chain:
TOOL_CHAIN

Exploration reasoning:
EXPLORATION_REASONING

Supporting exploration runs:
SUPPORT_RUNS

## Available CLI Tools

CLI_TOOL_REGISTRY

Requirements:
1. The task must be grounded in this exact project and its visible files.
2. The instruction must be a natural user request describing the final outcome,
   not a click-by-click UI recipe. Put operational hints in `task_guidance`.
3. The task must plausibly require the given tool chain in order.
3a. Tool-chain fidelity is mandatory: every tool in `Tool chain` must correspond
    to a required part of the final task, not a cosmetic or optional action.
3b. If the tool chain has 5 or more tools, design a genuinely multi-phase task:
    combine at least three of these phases when the seed supports them:
    inspect/open files, create or edit code, update `.vscode` configuration,
    use integrated terminal output, compare/review files, install/list/update
    extensions, add workspace folders, or run/debug a deterministic command.
3c. Avoid tasks whose whole success can be achieved by changing a single JSON
    key or creating one trivial file. For longer chains, require at least two
    persistent artifacts or one persistent artifact plus deterministic command
    output that the verifier can inspect.
4. Prefer reliable VS Code tasks:
   - edit or create project files
   - update workspace/user settings JSON
   - add or adjust keybindings
   - install/list extensions
   - open a file at a line, compare two files, or inspect diagnostics
   - use the integrated terminal to run a simple project command
   - fix code based on a failing script/test output, then save the changed file
   - make a cross-file rename/import/API update and review the changed files
5. Avoid transient UI-only success conditions such as cursor location, selection,
   active tab, scroll position, or a temporary command palette state.
6. The setup must stay light: place the seed tarball, extract it to
   `/home/user/Desktop/<seed_id>`, and launch `code --reuse-window` on that folder.
7. The evaluator must be a Python verifier with entrypoint `verify`.
8. The verifier must inspect persistent state:
   - project file contents
   - JSON settings/keybindings files
   - command output from a deterministic shell command
   - installed extensions via `code --list-extensions --show-versions`
   For longer-chain tasks, the verifier should award partial credit for each
   required persistent subgoal and should fail the unchanged seed.
9. The unchanged seed project should score 0.0, or below 0.1 if a guard for
   missing setup is needed.
10. If a task guidance CLI command uses VS Code, it must exactly match one of
    the listed `code` usage patterns. Do not invent `code --command` or
    `code --execute-command`.
11. `result_vm_path` should point to the project directory for multi-file tasks,
    or to the specific final file for single-file edit/create tasks.
12. Use absolute VM paths in verifier code, expected values, and any `code ...`
    snippets in `task_guidance` (for example:
    `code --reuse-window --goto /home/user/Desktop/<seed_id>/todo_app/core.py:1`).

Return ONLY one JSON block in this shape:
```json
{
  "instruction": "natural language task starting from an already-open VS Code project",
  "why_this_task_fits_this_seed": "one concise sentence",
  "seed_id": "seed identifier",
  "seed_resource": {
    "local_path": "resources/<seed>.tgz",
    "vm_path": "/home/user/Documents/<seed>.tgz",
    "launch_vm_path": "/home/user/Desktop/<seed_id>",
    "format": "tgz"
  },
  "light_setup_spec": {
    "files_to_place": [
      {
        "resource_path": "resources/<seed>.tgz",
        "path": "/home/user/Documents/<seed>.tgz"
      }
    ],
    "app_launch": {
      "pre_launch": [
        "rm -rf /home/user/Desktop/<seed_id> && mkdir -p /home/user/Desktop/<seed_id> && tar xzf /home/user/Documents/<seed>.tgz -C /home/user/Desktop/<seed_id>"
      ],
      "command": ["code", "--reuse-window", "/home/user/Desktop/<seed_id>"],
      "window_title": "Visual Studio Code"
    }
  },
  "evaluator": {
    "kind": "python_verifier",
    "entrypoint": "verify"
  },
  "verifier_code": "import os\\n\\ndef verify(result, expected, **kwargs) -> float:\\n    return 0.0",
  "task_guidance": "short operational hints, including exact `code ...` CLI snippets only if useful",
  "result_vm_path": "/home/user/Desktop/<seed_id>",
  "expected": {
    "type": "rule",
    "rules": {}
  },
  "snapshot": "desktop",
  "source": "file_based_synthesis",
  "related_apps": ["vscode"]
}
```
"""


VSCODE_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "vscode_open": ("open", "workspace", "project", "folder", "file"),
    "vscode_open_new_window": ("new window", "separate window", "open"),
    "vscode_add_folder": ("add folder", "workspace", "multi-root"),
    "vscode_goto": ("line", "goto", "go to", "open", "cursor"),
    "vscode_diff": ("diff", "compare", "comparison"),
    "vscode_merge": ("merge", "conflict", "three-way"),
    "vscode_wait_file_closed": ("wait", "close"),
    "vscode_install_extension": ("install", "extension", "vsix"),
    "vscode_uninstall_extension": ("uninstall", "remove", "extension"),
    "vscode_list_extensions": ("list", "extensions", "installed"),
    "vscode_status": ("status", "diagnostics", "process"),
    "vscode_open_user_settings_json": ("settings", "user settings", "json"),
    "vscode_open_keybindings_json": ("keybindings", "shortcut", "keyboard"),
}


@register_adapter
class VSCodeAdapter(AppAdapter):
    """Adapter for VS Code projects packaged as tarball seeds."""

    name = "vscode"
    supported_formats = ["tgz", "tar.gz"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        members: list[str] = []
        suffix_counts: dict[str, int] = {}
        total_size = 0
        try:
            with tarfile.open(seed.local_path, "r:gz") as tar:
                for member in tar.getmembers():
                    if not member.isfile():
                        continue
                    name = member.name
                    members.append(name)
                    total_size += int(member.size)
                    suffix = Path(name).suffix.lower() or "(none)"
                    suffix_counts[suffix] = suffix_counts.get(suffix, 0) + 1
        except Exception as exc:
            meta = {"introspection_source": "vscode_project_tarball", "error": str(exc)}
        else:
            meta = {
                "introspection_source": "vscode_project_tarball",
                "project_name": seed.metadata.get("project_name") or seed.seed_id,
                "file_count": len(members),
                "total_unpacked_size": total_size,
                "file_extensions": suffix_counts,
                "project_files": members[:80],
                "likely_project_type": seed.metadata.get("project_type", "mixed"),
                "suggested_task_focus": seed.metadata.get("task_focus", []),
            }
        out_path = output_dir / f"{seed.seed_id}.json"
        out_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        archive_name = Path(seed.local_path).name
        project_dir = f"/home/user/Desktop/{seed.seed_id}"
        return {
            "source_vm_path": f"/home/user/Documents/{archive_name}",
            "launch_vm_path": project_dir,
            "project_vm_path": project_dir,
        }

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        ok = vm.upload_file(seed.local_path, paths["source_vm_path"])
        if not ok:
            raise RuntimeError(f"Failed to upload VS Code seed tarball: {seed.local_path}")
        extract_cmd = (
            f"rm -rf {shlex.quote(paths['project_vm_path'])} && "
            f"mkdir -p {shlex.quote(paths['project_vm_path'])} && "
            f"tar xzf {shlex.quote(paths['source_vm_path'])} "
            f"-C {shlex.quote(paths['project_vm_path'])}"
        )
        out = vm.shell(extract_cmd, wait=1.0)
        if not out.get("ok"):
            raise RuntimeError(f"Failed to extract VS Code seed: {out.get('stderr', '')}")
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        project_dir = vm_paths["launch_vm_path"]
        return f"DISPLAY=:0 code --reuse-window {shlex.quote(project_dir)} >/tmp/vscode.log 2>&1 &"

    def build_kill_cmd(self) -> str:
        return "pkill -x code 2>/dev/null; pkill -x Code 2>/dev/null; true"

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        project_type = seed.metadata.get("project_type", "mixed")
        task_focus = seed.metadata.get("task_focus", [])
        focus = ", ".join(str(x) for x in task_focus) if task_focus else "file editing, settings, terminal commands"
        return (
            f"Explore the VS Code project at {vm_paths['launch_vm_path']} "
            f"(project_type={project_type}). Focus on: {focus}.\n"
            "Use VS Code GUI to inspect Explorer, files, settings, search, and integrated terminal. "
            "Use native `code` CLI only for GUI-linked actions such as opening the project, "
            "jumping to a file/line, showing diffs, or checking extensions."
        )

    def get_app_description(self) -> str:
        return (
            "Visual Studio Code is a code editor and project workspace. Typical tasks include "
            "opening a folder, editing source files, creating configuration files under .vscode, "
            "changing user or workspace settings, installing extensions, comparing files, and "
            "running project commands in the integrated terminal. The native `code` CLI links to "
            "the GUI for opening folders/files, goto line, diff/merge views, extension management, "
            "and status diagnostics, but persistent task success should be verified from files, "
            "JSON settings, command output, or extension lists rather than transient UI state."
        )

    def get_app_launch_wait(self) -> float:
        return 8.0

    def get_readiness_command(self) -> str | None:
        return "pgrep -f 'code|Code' >/dev/null && echo available"

    def get_cli_registry(self) -> list[dict[str, Any]]:
        cli_path = Path(__file__).resolve().parent.parent.parent / "tool_definitions" / "vscode-cli.json"
        if not cli_path.exists():
            return []
        return json.loads(cli_path.read_text(encoding="utf-8"))

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **CRITICAL - VS Code CLI/GUI sync:**\n"
            "  Native `code --reuse-window ...`, `code --goto ...`, and `code --diff ...` "
            "open or focus real VS Code GUI windows. After using shell commands that edit files, "
            "visually confirm VS Code refreshed the file. If VS Code shows a dirty buffer or file "
            "conflict, resolve it and save before finishing."
        )

    def get_synthesis_prompt(self) -> str:
        return VSCODE_SYNTHESIS_PROMPT

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return VSCODE_TOOL_SEMANTIC_TOKENS

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        return (
            "active editor",
            "active tab",
            "cursor position",
            "selection",
            "scroll position",
            "command palette",
        )

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        archive_name = Path(seed.local_path).name
        return {
            "files_to_place": [
                {
                    "resource_path": f"resources/{archive_name}",
                    "path": paths["source_vm_path"],
                }
            ],
            "app_launch": {
                "pre_launch": [
                    (
                        f"rm -rf {paths['project_vm_path']} && "
                        f"mkdir -p {paths['project_vm_path']} && "
                        f"tar xzf {paths['source_vm_path']} -C {paths['project_vm_path']}"
                    )
                ],
                "command": ["code", "--reuse-window", paths["launch_vm_path"]],
                "window_title": "Visual Studio Code",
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
