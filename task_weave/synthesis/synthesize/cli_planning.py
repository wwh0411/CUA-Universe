"""CLI planning step — decides which task steps use CLI vs GUI and generates code."""

from __future__ import annotations

import json
import re

from loguru import logger
from rich.console import Console
from rich.panel import Panel

from task_weave.synthesis.pipeline import SynthStep


# ---------------------------------------------------------------------------
# Prompt template
# ---------------------------------------------------------------------------

CLI_PLANNING_PROMPT = """\
You are an expert at Blender automation. Given a task package (instruction + tool chain), \
decide which steps should be executed via CLI (`blender -b <blend_file> --python-expr "..."`) \
and which require the GUI.

## Decision Rules — CLI-first principle

**If an operation can be expressed as a bpy API call, it MUST use CLI.** \
GUI is only for visual verification and operations that genuinely require seeing the screen.

### CLI (default for all bpy-expressible operations)
- Transforms: position, rotation, scale, coordinates
- Materials: create, assign, set Base Color / roughness / metallic / any shader parameter
- Objects: rename, duplicate (`obj.copy()` + `bpy.context.collection.objects.link()`), delete
- Export: GLB/FBX/OBJ/STL via `bpy.ops.export_scene.gltf(filepath=...)` etc.
- Import: same via `bpy.ops.import_scene.*`
- Modifiers: add, configure, apply (`bpy.ops.object.modifier_apply()`)
- Scene: add primitives, set world/lighting, toggle visibility, parent/unparent
- Data: vertex groups, shape keys, UV maps, armature bones, constraints
- Any property assignment or operator call available in bpy

### GUI (only when CLI is impossible)
- Operations that require **looking at the viewport** to decide what to do \
(e.g., "select the red object" when the object name is unknown)
- Drag-based interactions with no bpy equivalent (sculpting, weight painting freehand)
- **Visual verification** after CLI operations (this is mandatory — see below)

### Mandatory verification — CLI preferred
- After all operations, add a **CLI verification step** using \
`blender -b {blend_file} --python-expr "import bpy; print(...)"` to confirm results \
programmatically (e.g., print object names, material base color RGBA, check \
`os.path.exists('/path/to/file.glb')`).
- CLI verification is **precise and costs only 1 step** — always prefer it.
- GUI verification (File > Revert + visual check) is optional — only add it when the \
task explicitly requires visual confirmation or when CLI cannot cover the check.
- If you include a GUI step, insert "File > Revert (to reload CLI changes)" before it.

## Task Package

**Instruction:** {instruction}

**Tool Chain:**
{tool_chain}

**Seed Metadata:**
{seed_metadata}

## bpy API Reference

{bpy_reference}

## Output Format

Return a single JSON object:

```json
{{
  "steps": [
    {{
      "index": 1,
      "tool_name": "...",
      "mode": "cli",
      "reason": "why CLI is appropriate",
      "code": "blender -b {blend_file} --python-expr \\"import bpy; ...\\"",
      "revert_after": false
    }},
    {{
      "index": 2,
      "tool_name": "...",
      "mode": "gui",
      "reason": "why GUI is needed",
      "code": null,
      "revert_after": false
    }}
  ],
  "cli_enhanced_guidance": "A combined guidance string incorporating CLI commands and GUI instructions in execution order. Include File > Revert reminders between CLI→GUI transitions."
}}
```

Requirements for CLI steps:
- `code` must be a complete, executable `blender -b {blend_file} --python-expr "..."` command.
- Use `{blend_file}` as the working `.blend` file path for CLI edits. This may differ from `result_vm_path` when the task exports a separate final artifact.
- Each code snippet must be self-contained (import bpy, do the work, save).
- End each CLI snippet with `bpy.ops.wm.save_mainfile()` to persist changes.

Requirements for the guidance string:
- Numbered steps in execution order.
- CLI steps show the full command.
- GUI steps give concise action descriptions.
- Insert "File > Revert (to reload CLI changes)" between CLI→GUI transitions.
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_json_block(raw: str) -> dict:
    """Extract JSON from a fenced code block or raw text.

    LLMs sometimes emit literal newlines inside JSON string values
    (e.g. in multi-line ``code`` fields).  We apply several fixups.
    """
    blocks = re.findall(r"```(?:json)?\s*(.*?)\s*```", raw, re.DOTALL)
    text = blocks[0] if blocks else raw.strip()

    # Try 1: parse as-is
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Try 2: fix unescaped newlines inside JSON string values
    try:
        fixed = re.sub(
            r'("(?:[^"\\]|\\.)*")',
            lambda m: m.group(0).replace("\n", "\\n"),
            text,
            flags=re.DOTALL,
        )
        return json.loads(fixed)
    except json.JSONDecodeError:
        pass

    # Try 3: fix unescaped control chars and lone backslashes
    try:
        fixed = text
        fixed = fixed.replace("\t", "\\t")
        # Fix lone backslashes that aren't valid escape sequences
        fixed = re.sub(r'\\(?!["\\/bfnrtu])', r'\\\\', fixed)
        # Fix newlines inside strings
        fixed = re.sub(
            r'("(?:[^"\\]|\\.)*")',
            lambda m: m.group(0).replace("\n", "\\n"),
            fixed,
            flags=re.DOTALL,
        )
        return json.loads(fixed)
    except json.JSONDecodeError:
        pass

    # Try 4: extract individual fields via regex as last resort
    raise json.JSONDecodeError("All parse attempts failed", text, 0)


def _format_tool_chain(tool_chain: list[dict]) -> str:
    if not tool_chain:
        return "  (none)"
    lines = []
    for idx, tool in enumerate(tool_chain):
        name = tool.get("name", "?")
        desc = tool.get("description", "")
        usage = tool.get("usage", "")
        entry = f"  {idx + 1}. {name} — {desc}"
        if usage:
            entry += f"\n     usage: {usage}"
        lines.append(entry)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# SynthStep implementation
# ---------------------------------------------------------------------------

class CLIPlanningStep(SynthStep):
    """Analyze a task package and produce CLI-enhanced guidance."""

    name = "cli_planning"

    def build_messages(self, ctx: dict) -> list[dict]:
        task_package = ctx.get("task_package") or {}
        tool_chain = ctx.get("tool_chain") or []
        seed_record = ctx.get("seed_record")
        bpy_reference = ctx.get("bpy_reference", "")

        instruction = task_package.get("instruction", "")
        # Extract .blend file path from app_launch command
        blend_file = "{blend_file}"
        setup_spec = task_package.get("light_setup_spec", {})
        launch_cmd = setup_spec.get("app_launch", {}).get("command", [])
        if isinstance(launch_cmd, list):
            for arg in launch_cmd:
                if isinstance(arg, str) and arg.endswith(".blend"):
                    blend_file = arg
                    break
        if blend_file == "{blend_file}":
            blend_file = task_package.get("result_vm_path", "{blend_file}")
        seed_metadata = ""
        if seed_record is not None:
            seed_metadata = seed_record.to_prompt_block()

        prompt = (
            CLI_PLANNING_PROMPT
            .replace("{instruction}", instruction)
            .replace("{tool_chain}", _format_tool_chain(tool_chain))
            .replace("{seed_metadata}", seed_metadata)
            .replace("{bpy_reference}", bpy_reference or "(not provided)")
            .replace("{blend_file}", blend_file)
        )

        return [{"role": "user", "content": prompt}]

    def parse_response(self, raw: str, ctx: dict) -> dict:
        if not (raw or "").strip():
            logger.warning(f"[{self.name}] empty LLM response")
            return {
                "cli_enhanced_guidance": "",
                "cli_steps": [],
                "cli_planning_errors": ["empty_llm_response"],
            }

        try:
            data = _parse_json_block(raw)
        except Exception as exc:
            logger.warning(f"[{self.name}] failed to parse JSON: {exc}")
            return {
                "cli_enhanced_guidance": "",
                "cli_steps": [],
                "cli_planning_errors": [f"json_parse_error: {exc}"],
            }

        steps = data.get("steps", [])
        guidance = data.get("cli_enhanced_guidance", "")

        # Normalize steps
        cli_steps: list[dict] = []
        for step in steps:
            cli_steps.append({
                "index": step.get("index"),
                "tool_name": step.get("tool_name", ""),
                "mode": step.get("mode", "gui"),
                "reason": step.get("reason", ""),
                "code": step.get("code"),
                "revert_after": step.get("revert_after", False),
            })

        return {
            "cli_enhanced_guidance": guidance,
            "cli_steps": cli_steps,
            "cli_planning_errors": [],
        }

    def display(self, result: dict, console: Console) -> None:
        steps = result.get("cli_steps", [])
        errors = result.get("cli_planning_errors", [])
        guidance = result.get("cli_enhanced_guidance", "")

        cli_count = sum(1 for s in steps if s.get("mode") == "cli")
        gui_count = sum(1 for s in steps if s.get("mode") == "gui")

        lines = [
            f"steps: {len(steps)} total ({cli_count} CLI, {gui_count} GUI)",
        ]
        if errors:
            lines.append(f"errors: {', '.join(errors)}")
        if guidance:
            lines.append(f"guidance: {guidance[:120]}{'...' if len(guidance) > 120 else ''}")

        console.print(
            Panel("\n".join(lines), title="[bold]cli_planning[/bold]", border_style="green")
        )
