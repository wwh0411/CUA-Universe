"""LLM-based tool chain cleanup — dedup GUI/CLI tools and remove redundancy."""

from __future__ import annotations

import json
import re

from rich.console import Console
from rich.panel import Panel

from task_weave.synthesis.pipeline import SynthStep
from task_weave.synthesis.cli_tools import format_tools_short


CLEANUP_PROMPT = """\
You are cleaning up a tool chain for an {app_name} GUI+CLI benchmark task.

## Problem

The tool chain below may contain:
1. **GUI tools that duplicate CLI tools** — e.g., a GUI "set_material_base_color" when \
CLI `material_set` does the same thing more reliably.
2. **Redundant GUI tools** — e.g., both "set_material_base_color" and "open_material_color_picker" \
which are the same operation.
3. **Navigation-only tools** that add no value as standalone chain items — e.g., "enter_material_shading_workspace" \
is just a navigation step, not a goal.

## Available CLI Tools

These CLI tools are registered and available for this app:

{cli_tools}

## Current Tool Chain

{tool_chain}

## Rules

1. **Replace GUI tools with CLI equivalents** when a CLI tool covers the same operation. \
For example: GUI "set_material_base_color" → CLI `material_set --prop color --value ...`
2. **Remove duplicate GUI tools** that do the same thing (keep the more specific one).
3. **Remove pure navigation tools** (workspace switching, panel opening, view framing) \
unless the task genuinely requires visual navigation as a step.
4. **Keep GUI tools** that have NO CLI equivalent: visual verification, drag-based sculpting, \
freehand painting, or selecting unknown objects by appearance.
5. **Mark each tool** as "cli" or "gui" mode.
6. The cleaned chain should be **shorter** and **non-redundant** while preserving all \
substantive operations.

## Output

Return ONLY a JSON object:

```json
{
  "cleaned_chain": [
    {
      "name": "tool_name",
      "description": "what it does",
      "mode": "cli",
      "cli_command": "material_create --name Red --color 1,0,0,1",
      "reason": "why cli/gui"
    }
  ],
  "removed": [
    {
      "name": "removed_tool",
      "reason": "duplicate of material_set CLI"
    }
  ]
}
```

For CLI tools, `cli_command` should be a realistic command using the canonical tool name or registry usage pattern.
For GUI tools, `cli_command` should be null.
"""


def _format_tool_chain_for_cleanup(chain: list[dict]) -> str:
    lines = []
    for idx, tool in enumerate(chain, 1):
        name = tool.get("name", "?")
        desc = tool.get("description", "")
        families = tool.get("families", [])
        lines.append(f"  {idx}. {name} — {desc} [families: {', '.join(families)}]")
    return "\n".join(lines) or "  (empty)"


def _parse_json_block(raw: str) -> dict:
    blocks = re.findall(r"```(?:json)?\s*(.*?)\s*```", raw, re.DOTALL)
    text = blocks[0] if blocks else raw.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # Fix unescaped newlines inside strings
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
    raise json.JSONDecodeError("Failed to parse cleanup response", text, 0)


class ToolChainCleanupStep(SynthStep):
    """Use LLM to deduplicate and clean a tool chain (GUI/CLI overlap removal)."""

    name = "tool_chain_cleanup"

    def build_messages(self, ctx: dict) -> list[dict]:
        tool_chain = ctx.get("tool_chain", [])
        app_name = ctx.get("app_name", "desktop app")
        cli_tools = ctx.get("cli_tools", [])
        prompt = (
            CLEANUP_PROMPT
            .replace("{app_name}", app_name)
            .replace("{cli_tools}", format_tools_short(cli_tools))
            .replace("{tool_chain}", _format_tool_chain_for_cleanup(tool_chain))
        )
        return [{"role": "user", "content": prompt}]

    def parse_response(self, raw: str, ctx: dict) -> dict:
        if not (raw or "").strip():
            return {
                "cleaned_chain": ctx.get("tool_chain", []),
                "removed_tools": [],
                "cleanup_errors": ["empty_llm_response"],
            }
        try:
            data = _parse_json_block(raw)
        except Exception as exc:
            return {
                "cleaned_chain": ctx.get("tool_chain", []),
                "removed_tools": [],
                "cleanup_errors": [f"json_parse_error: {exc}"],
            }

        cleaned = data.get("cleaned_chain", [])
        removed = data.get("removed", [])
        original_by_name = {
            str(tool.get("name", "") or ""): tool
            for tool in ctx.get("tool_chain", [])
            if str(tool.get("name", "") or "")
        }

        # Normalize cleaned chain items
        normalized: list[dict] = []
        for item in cleaned:
            name = item.get("name", "")
            original = original_by_name.get(name, {})
            normalized.append({
                "name": name,
                "description": item.get("description", "") or original.get("description", ""),
                "mode": item.get("mode", "gui"),
                "cli_command": item.get("cli_command"),
                "reason": item.get("reason", ""),
                "families": item.get("families", []) or original.get("families", []),
                "merged_from": original.get("merged_from", [name] if name else []),
                "goal_hints": original.get("goal_hints", []),
                **({"usage": original["usage"]} if original.get("usage") else {}),
            })

        return {
            "cleaned_chain": normalized,
            "removed_tools": removed,
            "cleanup_errors": [],
        }

    def display(self, result: dict, console: Console) -> None:
        cleaned = result.get("cleaned_chain", [])
        removed = result.get("removed_tools", [])
        errors = result.get("cleanup_errors", [])

        cli_count = sum(1 for t in cleaned if t.get("mode") == "cli")
        gui_count = sum(1 for t in cleaned if t.get("mode") == "gui")

        lines = [
            f"cleaned: {len(cleaned)} tools ({cli_count} CLI, {gui_count} GUI)",
            f"removed: {len(removed)} tools",
        ]
        if errors:
            lines.append(f"errors: {', '.join(errors)}")
        for r in removed[:5]:
            lines.append(f"  - {r.get('name', '?')}: {r.get('reason', '')}")

        console.print(
            Panel("\n".join(lines), title="[bold]tool_chain_cleanup[/bold]", border_style="yellow")
        )
