"""ToolDeduplicationStep — LLM-based semantic deduplication and merging of tool candidates."""

from __future__ import annotations

import json
import re

from loguru import logger
from rich.console import Console
from rich.table import Table

from task_weave.synthesis.pipeline import SynthStep


PROMPT = """
You are consolidating a set of GUI and CLI automation tools that may contain duplicates or near-duplicates.

Your task:
1. Group tools that are semantically equivalent or nearly identical (same core action, even if named differently or using different modes).
2. For each group, produce ONE canonical tool with the best possible name and a merged description.
3. Tools that are unique (no duplicates) pass through unchanged.

Rules:
- Two tools are duplicates if they automate the same core operation (e.g., GUI "set_material_base_color" and CLI "material_set" both change material color).
- **CLI tools are pre-validated and take absolute priority.** Their names are stable API identifiers used by downstream systems. You MUST NOT rename, rephrase, or alter any CLI tool name. Always use the exact CLI tool name as the canonical name.
- When a GUI tool duplicates a CLI tool, REMOVE the GUI tool and merge its description into the CLI tool entry. The output entry must use the CLI tool's exact name and preserve its "usage" field.
- Only merge GUI into CLI when the match is high-confidence. The tool must have the same primary object, same action, and similar granularity as the CLI tool.
- Do NOT merge a compound GUI workflow into a single atomic CLI tool unless the GUI tool is clearly just another surface form of that same atomic operation.
- Keep object boundaries strict. In particular, do NOT merge across different objects such as shape vs connector, page vs layer, or shape-label vs connector-label.
- If you are uncertain whether a GUI tool and a CLI tool are truly the same operation, KEEP the GUI tool as a separate tool.
- High-confidence examples:
  * GUI "rename_selected_object" → merge into CLI "object_set" (renaming is setting the name property)
  * GUI "duplicate_selected_object" → merge into CLI "object_duplicate"
  * GUI "export_scene_glb" / "export_selected_as_glb" → merge into CLI "export_gltf"
  * GUI "export_selected_obj" → merge into CLI "export_obj"
  * GUI "assign_new_material" / "create_material" → merge into CLI "material_create" or "material_assign"
  * GUI "set_material_base_color" / "change_fill_color" → merge into CLI "material_set" or the equivalent style CLI tool
  * GUI "switch_render_engine" / "configure_render" → merge into CLI "render_settings"
  * GUI "add_camera" / "add_camera_and_frame" → merge into CLI "camera_add"
  * GUI "add_sun_light" / "add_light" → merge into CLI "light_add"
  * GUI "set_object_transform" / "scale_object" / "move_object" → merge into CLI "object_transform"
- GUI tools that merely navigate to a panel (e.g., "open_material_color_picker", "enter_material_shading_workspace", "switch_to_shading_workspace") are navigation steps, NOT substantive tools. Remove them entirely.
- Only keep GUI tools that have NO CLI equivalent AND perform a substantive action (not just navigation).
- The merged description should combine the most concrete details from all variants.
- Do NOT merge tools that are meaningfully different (e.g., "export_gltf" and "export_obj" differ in format and should stay separate).
- Preserve any "usage" field from CLI tools in the output — copy it exactly.

Tool candidates:
TOOL_LIST

Output format — return ONLY a valid JSON array, no extra text:
[
  {
    "name": "<canonical_tool_name — MUST be the CLI tool name if one exists in the group>",
    "description": "<merged description>",
    "merged_from": ["<original_name_1>", "<original_name_2>", ...],
    "usage": "<CLI usage string if this is a CLI tool, otherwise null>"
  },
  ...
]

If a tool has no duplicates, its "merged_from" list should contain only its own name.
"""


def _infer_primary_object(name: str) -> str:
    lowered = str(name or "").lower()
    object_tokens = [
        ("connector_label", ("connector_label", "edge_label", "connect_label")),
        ("shape_label", ("shape_label", "object_label")),
        ("connector", ("connector", "connect_", "edge")),
        ("shape", ("shape", "vertex", "node")),
        ("page", ("page", "tab", "diagram_page")),
        ("layer", ("layer",)),
        ("theme", ("theme",)),
        ("outline", ("outline",)),
        ("viewport", ("zoom", "viewport", "window", "view")),
        ("property", ("property", "metadata", "custom_data", "data_")),
    ]
    for label, hints in object_tokens:
        if any(hint in lowered for hint in hints):
            return label
    return ""


def _is_compound_gui_name(name: str) -> bool:
    lowered = str(name or "").lower()
    compound_markers = (
        " and ",
        "and_",
        "with_",
        "_with_",
        "then_",
        "_to_",
        "branch",
        "workflow",
    )
    return any(marker in lowered for marker in compound_markers)


class ToolDeduplicationStep(SynthStep):
    """Semantically deduplicate and merge tool candidates via a single LLM call.

    ctx inputs:
        filtered_tools  list[dict]  — tools that passed Stage 2 filtering

    ctx outputs:
        tool_pool       list[dict]  — deduplicated, merged tools ({name, description})
    """

    name = "tool_deduplication"

    def build_messages(self, ctx: dict) -> list[dict]:
        tools: list[dict] = ctx.get("filtered_tools", [])
        if not tools:
            raise ValueError("[tool_deduplication] ctx['filtered_tools'] is empty.")

        lines = []
        for i, t in enumerate(tools):
            line = f"{i + 1}. {t['name']}: {t.get('description', '')}"
            usage = t.get("usage", "")
            if usage:
                line += f"  [CLI] usage: {usage}"
            lines.append(line)
        tool_lines = "\n".join(lines)
        prompt = PROMPT.replace("TOOL_LIST", tool_lines)
        return [{"role": "user", "content": prompt}]

    def parse_response(self, raw: str, ctx: dict) -> dict:
        items: list[dict] = []
        m = re.search(r"\[.*\]", raw, re.DOTALL)
        if m:
            try:
                items = json.loads(m.group(0))
            except json.JSONDecodeError as e:
                logger.warning(f"[tool_deduplication] JSON parse error: {e}")

        if not items:
            # Fallback: name-based dedup
            logger.warning("[tool_deduplication] parse failed, falling back to name-based dedup")
            seen: set[str] = set()
            pool: list[dict] = []
            for t in ctx.get("filtered_tools", []):
                n = t.get("name", "")
                if n and n not in seen:
                    seen.add(n)
                    pool.append({"name": n, "description": t.get("description", ""), "merged_from": [n]})
            return {"tool_pool": pool}

        tool_pool = [
            {
                "name": item.get("name", ""),
                "description": item.get("description", ""),
                "merged_from": item.get("merged_from", [item.get("name", "")]),
                **({"usage": item["usage"]} if item.get("usage") else {}),
            }
            for item in items
            if item.get("name")
        ]

        # Post-processing: ensure CLI tool names are never altered by LLM.
        # Build a lookup of original CLI tools by name.
        cli_by_name = {
            t["name"]: t for t in ctx.get("filtered_tools", []) if t.get("usage")
        }
        if cli_by_name:
            original_by_name = {
                str(t.get("name", "") or ""): t
                for t in ctx.get("filtered_tools", [])
                if str(t.get("name", "") or "")
            }

            # 1. If a pool entry has merged_from containing a CLI name but used
            #    a different canonical name, restore the CLI name.
            pool_names: set[str] = set()
            for entry in tool_pool:
                merged = entry.get("merged_from", [])
                for orig_name in merged:
                    if orig_name in cli_by_name and entry["name"] != orig_name:
                        logger.info(
                            f"[tool_deduplication] restoring CLI name: "
                            f"{entry['name']} → {orig_name}"
                        )
                        entry["name"] = orig_name
                        entry["usage"] = cli_by_name[orig_name].get("usage", "")
                        break
                pool_names.add(entry["name"])

            # 2. Ensure every CLI tool appears in the pool (LLM may have dropped some).
            for cli_name, cli_tool in cli_by_name.items():
                if cli_name not in pool_names:
                    logger.info(
                        f"[tool_deduplication] re-adding dropped CLI tool: {cli_name}"
                    )
                    tool_pool.append({
                        "name": cli_name,
                        "description": cli_tool.get("description", ""),
                        "merged_from": [cli_name],
                        "usage": cli_tool.get("usage", ""),
                    })

            # 3. Conservative structural guard: if the LLM merged GUI tools into
            #    a CLI tool across different primary objects or merged obviously
            #    compound GUI workflows into a single atomic CLI tool, restore
            #    those GUI tools as separate entries instead of forcing the merge.
            restored_gui: list[dict] = []
            pool_names = {entry["name"] for entry in tool_pool}
            for entry in tool_pool:
                if not entry.get("usage"):
                    continue
                cli_name = entry["name"]
                cli_object = _infer_primary_object(cli_name)
                merged_from = list(entry.get("merged_from", []) or [])
                kept_merged: list[str] = []
                for orig_name in merged_from:
                    if orig_name == cli_name or orig_name in cli_by_name:
                        kept_merged.append(orig_name)
                        continue

                    orig_tool = original_by_name.get(orig_name)
                    if not orig_tool or orig_tool.get("usage"):
                        kept_merged.append(orig_name)
                        continue

                    orig_object = _infer_primary_object(orig_name)
                    object_conflict = bool(
                        cli_object and orig_object and cli_object != orig_object
                    )
                    compound_conflict = _is_compound_gui_name(orig_name)
                    if object_conflict or compound_conflict:
                        logger.info(
                            f"[tool_deduplication] restoring GUI tool '{orig_name}' "
                            f"from CLI '{cli_name}' "
                            f"(object_conflict={object_conflict}, compound={compound_conflict})"
                        )
                        if orig_name not in pool_names:
                            restored_gui.append({
                                "name": orig_name,
                                "description": orig_tool.get("description", ""),
                                "merged_from": [orig_name],
                            })
                            pool_names.add(orig_name)
                        continue

                    kept_merged.append(orig_name)
                entry["merged_from"] = kept_merged or [cli_name]

            if restored_gui:
                tool_pool.extend(restored_gui)

            # 4. GUI whitelist: restore high-value GUI tools that were merged
            #    into CLI but represent distinct interaction patterns.
            #    These are specified via ctx["gui_whitelist"] (list of dicts
            #    with "name" and keyword "match" patterns).
            gui_whitelist = ctx.get("gui_whitelist", [])
            if gui_whitelist:
                pool_names_final = {entry["name"] for entry in tool_pool}
                gui_by_name: dict[str, dict] = {}
                for t in ctx.get("filtered_tools", []):
                    if not t.get("usage"):
                        n = t.get("name", "")
                        if n and n not in gui_by_name:
                            gui_by_name[n] = t

                for wl in gui_whitelist:
                    wl_name = wl["name"]
                    wl_match = [kw.lower() for kw in wl.get("match", [])]
                    if wl_name in pool_names_final:
                        continue  # already in pool

                    # Find best original GUI tool matching keywords
                    best: dict | None = None
                    best_score = 0
                    for gname, gtool in gui_by_name.items():
                        text = (gname + " " + gtool.get("description", "")).lower()
                        score = sum(1 for kw in wl_match if kw in text)
                        if score > best_score:
                            best_score = score
                            best = gtool
                            best_name = gname

                    if best and best_score > 0:
                        tool_pool.append({
                            "name": wl_name,
                            "description": wl.get("description", best.get("description", "")),
                            "merged_from": [best_name],
                        })
                        logger.info(
                            f"[tool_deduplication] whitelist restored GUI: "
                            f"'{wl_name}' (from '{best_name}')"
                        )
                    else:
                        # No match found, add with provided description
                        if wl.get("description"):
                            tool_pool.append({
                                "name": wl_name,
                                "description": wl["description"],
                                "merged_from": [wl_name],
                            })
                            logger.info(
                                f"[tool_deduplication] whitelist added GUI: '{wl_name}'"
                            )

        before = len(ctx.get("filtered_tools", []))
        after = len(tool_pool)
        merged_count = sum(1 for t in tool_pool if len(t.get("merged_from", [])) > 1)
        logger.info(
            f"[tool_deduplication] {before} → {after} tools "
            f"({merged_count} merge group(s))"
        )
        return {"tool_pool": tool_pool}

    def display(self, result: dict, console: Console) -> None:
        pool = result.get("tool_pool", [])
        table = Table(title="Tool Pool after Deduplication", show_lines=True)
        table.add_column("Name", style="cyan", min_width=30)
        table.add_column("Merged From", style="dim", min_width=20)
        table.add_column("Description", style="white")

        for t in pool:
            merged = t.get("merged_from", [])
            merged_str = ", ".join(merged) if len(merged) > 1 else "—"
            table.add_row(t["name"], merged_str, t.get("description", "")[:120])

        console.print(table)
        merged_groups = sum(1 for t in pool if len(t.get("merged_from", [])) > 1)
        console.print(
            f"[bold]{len(pool)}[/bold] unique tool(s) "
            f"([bold green]{merged_groups}[/bold green] merge group(s))"
        )
