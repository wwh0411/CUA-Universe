"""draw.io application adapter for file-based synthesis."""

from __future__ import annotations

import base64
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.seed_manifest import SeedRecord


# ---------------------------------------------------------------------------
# draw.io introspection helpers
# ---------------------------------------------------------------------------


def _decode_diagram_content(encoded: str) -> str:
    """Decode compressed diagram content (base64 + deflate)."""
    decoded = base64.b64decode(encoded)
    # Try inflate (raw deflate, wbits=-15; or zlib with header)
    try:
        xml_bytes = zlib.decompress(decoded, -15)
    except zlib.error:
        try:
            xml_bytes = zlib.decompress(decoded)
        except zlib.error:
            # Might already be plain text
            return decoded.decode("utf-8")
    xml_str = xml_bytes.decode("utf-8")
    # URL decode
    xml_str = urllib.parse.unquote(xml_str)
    return xml_str


def _parse_drawio_xml(file_path: str) -> dict[str, Any]:
    """Parse a .drawio XML file and extract structural metadata."""
    tree = ET.parse(file_path)
    root = tree.getroot()

    pages = list(root.iter("diagram"))
    page_names = [p.get("name", f"Page_{i}") for i, p in enumerate(pages)]

    # Collect all mxCells — some may be in compressed diagram content
    all_cells: list[ET.Element] = list(root.iter("mxCell"))

    # If diagrams have compressed content (text inside <diagram> tag), decode them
    for diagram in pages:
        text = (diagram.text or "").strip()
        if text and not list(diagram):
            # Compressed content — decode and parse
            try:
                xml_str = _decode_diagram_content(text)
                inner_root = ET.fromstring(xml_str)
                all_cells.extend(inner_root.iter("mxCell"))
            except Exception:
                pass

    vertices = [c for c in all_cells if c.get("vertex") == "1"]
    edges = [c for c in all_cells if c.get("edge") == "1"]

    # Extract labels
    shape_labels = []
    for v in vertices:
        value = (v.get("value") or "").strip()
        if value:
            # Strip HTML tags
            clean = re.sub(r"<[^>]+>", "", value).strip()
            if clean:
                shape_labels.append(clean)

    # Extract style summary
    fill_colors: list[str] = []
    stroke_colors: list[str] = []
    for v in vertices:
        style = v.get("style", "")
        fill_match = re.search(r"fillColor=(#[0-9a-fA-F]{6})", style)
        stroke_match = re.search(r"strokeColor=(#[0-9a-fA-F]{6})", style)
        if fill_match:
            fill_colors.append(fill_match.group(1))
        if stroke_match:
            stroke_colors.append(stroke_match.group(1))

    # Compute bounding box
    geometries = list(root.iter("mxGeometry"))
    xs, ys, ws, hs = [], [], [], []
    for g in geometries:
        x = g.get("x")
        y = g.get("y")
        w = g.get("width")
        h = g.get("height")
        if x is not None:
            xs.append(float(x))
        if y is not None:
            ys.append(float(y))
        if w is not None:
            ws.append(float(w))
        if h is not None:
            hs.append(float(h))

    bounds = {}
    if xs and ys:
        bounds = {
            "min_x": min(xs),
            "min_y": min(ys),
            "max_x": max(xs) + (max(ws) if ws else 0),
            "max_y": max(ys) + (max(hs) if hs else 0),
        }

    # Unique colors (top 5)
    unique_fills = list(dict.fromkeys(fill_colors))[:5]
    unique_strokes = list(dict.fromkeys(stroke_colors))[:5]

    return {
        "introspection_source": "drawio_xml",
        "page_count": len(pages),
        "page_names": page_names[:10],
        "shape_count": len(vertices),
        "edge_count": len(edges),
        "total_cell_count": len(all_cells),
        "shape_labels": shape_labels[:30],
        "labeled_shape_count": len(shape_labels),
        "fill_colors": unique_fills,
        "stroke_colors": unique_strokes,
        "geometry_bounds": bounds,
    }


# ---------------------------------------------------------------------------
# draw.io synthesis prompt
# ---------------------------------------------------------------------------

DRAWIO_SYNTHESIS_PROMPT = """\
You are designing a file-based desktop GUI benchmark task for draw.io.

You are given:
- a specific seed .drawio diagram file that will exist before the task starts
- screenshots from exploring this seed in draw.io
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
1. The task must be grounded in this exact seed diagram file.
2. The instruction must read like a natural user request.
2a. The instruction must describe the desired final result, not a click-by-click recipe. Put operational hints in `task_guidance`, not in `instruction`.
3. The task must plausibly require the given tool chain in order.
3b. Prefer tasks that use one or two coherent edits directly supported by the seed metadata.
3c. Optimize for reliability — prefer tasks completable in 6-10 actions.
3d. Prefer concrete operations: restyle shapes, add/remove nodes, change labels, modify connectors, reorganize layout.
3e. Avoid tasks requiring pixel-perfect positioning unless clearly supported by evidence.
3f. Every task must end in at least one persistent file change (not just selection or view change).
4. The setup must stay light: only place the seed .drawio file and launch draw.io.
5. The evaluator must be a Python verifier with entrypoint `verify`.
6. The verifier must check meaningful properties of the final .drawio file.
6a. Use `xml.etree.ElementTree` to parse the .drawio XML and check structural/style properties.
6b. Prefer a small verification rubric with 3-5 explicit checks and partial credit. The checks should be independent and tied to the requested final result, not merely to the tool names.
6c. If the task edits shape styles, labels, or connections, the verifier must inspect those exact changes.
6c. Result path policy:
    - If the task requires semantic verification of draw.io structure (shapes, labels, styles, connectors, pages, layers, or diagram XML), set `result_vm_path` to the saved `.drawio` file and make `verifier_code` inspect only the `result` argument.
    - Only set `result_vm_path` to `.png`, `.svg`, `.pdf`, `.jpg`, or `.jpeg` for a pure export task where the verifier can judge the exported artifact itself without needing mxCell/XML structure.
    - If a task edits the diagram and also asks for an export, use a two-artifact contract: set `result_vm_path` to the edited `.drawio` file, set `expected.export_vm_path` to the exported file path, and have `verifier_code` inspect both `result` and `expected["export_vm_path"]`.
    - Never hardcode a second `/home/user/Documents/...` path in `verifier_code`. Additional files must be declared in `expected` and read from `expected`, for example `export_path = expected.get("export_vm_path", "")`.
6d. Match the verifier rubric to the operation type instead of using shallow existence checks:
    - For page creation, duplication, or rename tasks, inspect `<diagram>` pages. Check the required page names/counts, and when a page is supposed to be duplicated or copied, compare the original and new page contents using a semantic signature such as decoded mxCell labels, vertex/edge counts, and representative styles. Do not give full credit for page name alone.
    - For style tasks, locate the target cells by stable labels, IDs, or semantic labels from the seed, then check the exact requested style properties (for example fillColor, strokeColor, fontColor, dashed, rounded) on every required target. Do not score unrelated helper vertices, blank labels, containers, or text-only cells unless the instruction explicitly targets them. Do not give full credit for "all targets are consistent" unless they also match the requested values.
    - For new-file or new-diagram tasks, verify that `result` points to the requested output filename, the file is valid draw.io XML, required shape labels are present, the expected number of vertices/edges exists, and required connectors link the intended labeled nodes. Do not give full credit for file existence or labels alone.
    - For connector tasks, build a label-to-cell-id map for the relevant source and target shapes, then check edge cells for the exact source id, target id, connector label, and style properties when specified. A connector label alone is not enough for full credit because it can be attached to the wrong edge.
    - For edit-plus-export tasks, make the XML-level semantic checks worth most of the score (at least 0.75 total) and make the export-file existence/header check a small separate check (at most 0.25). The export check must read only `expected.get("export_vm_path", "")`.
    - If a tool chain contains a transient UI operation such as fit-to-window, zoom, selection, visibility toggling, or opening a panel, the task must still ask for a persistent edit, and the verifier must ignore the transient UI operation unless it is encoded in the saved draw.io XML.
    - The unchanged original seed file should score 0.0, or at most a tiny score below 0.1 if the verifier reserves a malformed-file guard. Do not award task credit for properties that are already true in the seed, such as "file is valid draw.io", "original labels still exist", or "at least N original shapes remain". Preservation checks may be used only as prerequisites or guards, not as standalone scoring items.
6e. draw.io files may store mxGraph content either as plain nested XML or as compressed text inside `<diagram>` elements. If needed, include a small helper in the verifier to collect mxCell elements from both representations.
7. The verifier code will be executed by normal `python3` on the VM. Use `xml.etree.ElementTree` for parsing.
7a. Good pattern: parse the XML, iterate mxCell elements, check vertex/edge attributes and styles.
7b. The verifier should handle parse errors gracefully and return 0.0 if the file is missing or malformed.
8. The verifier must stay consistent with the task contract.
8a. Use the `result` argument as the path to inspect.
8b. Make sure `result_vm_path` matches the file path in the instruction.
8c. Good verifier pattern:
    `if not result or not os.path.exists(result): return 0.0`
    `tree = ET.parse(result)`
9. Keep the setup deterministic.
10. The seed file will already be open in draw.io when the task starts. Do NOT ask the agent to open the file.
11. If CLI tools (marked with [CLI]) are in the tool chain, the agent can execute shell commands. The task_guidance should mention CLI as an alternative path. The instruction should remain method-agnostic.
12. The task guidance should make the task easier:
12a. Mention the likely first anchor (which shape to select), likely panels/menus, and one fallback.
12b. Keep `instruction` concise and outcome-focused.

Return ONLY one JSON block in this shape:
```json
{
  "instruction": "natural language task that starts from an already-open diagram",
  "why_this_task_fits_this_seed": "one concise sentence",
  "seed_id": "seed identifier",
  "seed_resource": {
    "local_path": "resources/diagram.drawio",
    "vm_path": "/home/user/Documents/diagram.drawio",
    "format": "drawio"
  },
  "light_setup_spec": {
    "files_to_place": [
      {
        "resource_path": "resources/diagram.drawio",
        "path": "/home/user/Documents/diagram.drawio"
      }
    ],
    "app_launch": {
      "command": ["drawio", "/home/user/Documents/diagram.drawio"],
      "window_title": "diagram.drawio"
    }
  },
  "evaluator": {
    "kind": "python_verifier",
    "entrypoint": "verify"
  },
  "verifier_code": "import os\\nimport xml.etree.ElementTree as ET\\n\\ndef verify(result, expected, **kwargs) -> float:\\n    if not result or not os.path.exists(result):\\n        return 0.0\\n    # parse and check\\n    return 0.0",
  "task_guidance": "optional short guidance",
  "result_vm_path": "/home/user/Documents/diagram.drawio",
  "expected": {
    "type": "rule",
    "rules": {},
    "export_vm_path": "/home/user/Documents/diagram.png"
  },
  "snapshot": "desktop",
  "source": "file_based_synthesis",
  "related_apps": ["drawio"]
}
```
"""

# ---------------------------------------------------------------------------
# draw.io tool semantic tokens
# ---------------------------------------------------------------------------

DRAWIO_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "drawio_shape_add": ("add", "shape", "node", "vertex", "rectangle", "ellipse"),
    "drawio_shape_style": ("style", "color", "fill", "stroke", "font", "fillColor", "strokeColor"),
    "drawio_shape_resize": ("resize", "width", "height", "geometry", "size"),
    "drawio_shape_move": ("move", "position", "x", "y", "geometry"),
    "drawio_shape_remove": ("delete", "remove", "shape"),
    "drawio_shape_label": ("label", "text", "value", "rename"),
    "drawio_connect_add": ("connect", "edge", "link", "arrow", "connector"),
    "drawio_connect_remove": ("disconnect", "remove", "edge", "connector"),
    "drawio_connect_label": ("edge", "connector", "label", "text", "rename"),
    "drawio_connect_style": ("edge", "style", "arrow", "dashed", "curved"),
    "drawio_page_add": ("page", "tab", "diagram", "new page"),
    "drawio_page_remove": ("page", "remove", "delete", "tab"),
    "drawio_page_rename": ("page", "rename", "tab"),
    "drawio_page_list": ("page", "list", "tab"),
    "drawio_project_new": ("new", "create", "project", "file"),
    "drawio_project_open": ("open", "project", "file"),
    "drawio_project_save": ("save", "project", "file"),
    "drawio_project_info": ("metadata", "shape count", "page count", "project info"),
    "drawio_project_xml": ("xml", "raw xml", "mxgraph"),
    "drawio_shape_list": ("shape", "list", "id", "position"),
    "drawio_connect_list": ("connector", "edge", "list", "id"),
    "drawio_export_render": ("export", "png", "svg", "pdf", "render"),
    # Legacy GUI names retained for backward compatibility with existing chains.
    "drawio_shape_delete": ("delete", "remove", "shape"),
    "drawio_connect_delete": ("disconnect", "remove", "edge", "connector"),
    "drawio_export_png": ("export", "png", "image"),
    "drawio_export_svg": ("export", "svg", "vector"),
    "drawio_export_pdf": ("export", "pdf"),
}


# ---------------------------------------------------------------------------
# DrawioAdapter class
# ---------------------------------------------------------------------------

@register_adapter
class DrawioAdapter(AppAdapter):
    """Adapter for draw.io diagram editor (.drawio files)."""

    name = "drawio"
    supported_formats = ["drawio"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{seed.seed_id}.json"

        meta = _parse_drawio_xml(seed.local_path)
        output_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        name = Path(seed.local_path).name
        vm_path = f"/home/user/Documents/{name}"
        return {
            "source_vm_path": vm_path,
            "launch_vm_path": vm_path,
        }

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        ok = vm.upload_file(seed.local_path, paths["source_vm_path"])
        if not ok:
            raise RuntimeError(f"Failed to upload seed to VM: {seed.local_path}")
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        return f"DISPLAY=:0 drawio '{vm_paths['launch_vm_path']}' --no-sandbox > /tmp/drawio.log 2>&1 &"

    def build_kill_cmd(self) -> str:
        return "pkill -f drawio || true"

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        return (
            f"Explore this draw.io diagram: {seed.seed_id}. "
            f"File: {vm_paths['launch_vm_path']}. "
            "Focus on diagram structure (shapes, connectors, labels, styles), "
            "layout patterns, and editing opportunities such as "
            "adding/removing shapes, restyling colors, changing labels, "
            "modifying connections, or reorganizing layout."
        )

    def get_app_description(self) -> str:
        return (
            "draw.io — open-source diagram editor. "
            "Supports flowcharts, UML, network topologies, org charts, etc. "
            "Key features: shape add/delete/style, connector routing, label editing, "
            "page management, export to PNG/SVG/PDF. "
            "Main UI: canvas, shape panel (left), format panel (right), menu bar. "
            "File format: XML-based .drawio with mxCell elements for vertices and edges."
        )

    def get_app_launch_wait(self) -> float:
        return 8.0

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        from task_weave.synthesis.explore.goals import DRAWIO_GOAL_ORDER
        return list(DRAWIO_GOAL_ORDER)

    def get_synthesis_prompt(self) -> str:
        return DRAWIO_SYNTHESIS_PROMPT

    def get_cli_registry(self) -> list[dict[str, Any]]:
        cli_path = Path(__file__).resolve().parent.parent.parent / "tool_definitions" / "cli-anything-drawio.json"
        if not cli_path.exists():
            return []
        with open(cli_path, encoding="utf-8") as f:
            return json.load(f)

    def get_gui_whitelist(self) -> list[dict[str, Any]]:
        """GUI tools that remain distinct from the draw.io CLI registry."""
        return [
            {
                "name": "align_distribute_shapes",
                "match": ["align", "distribute", "spacing"],
                "description": "Align or evenly distribute multiple shapes on the canvas.",
            },
            {
                "name": "auto_layout_diagram",
                "match": ["auto-layout", "layout", "arrange"],
                "description": "Apply draw.io layout or arrange commands to reorganize part of the diagram.",
            },
            {
                "name": "group_or_ungroup_shapes",
                "match": ["group", "ungroup", "container"],
                "description": "Group or ungroup shapes to change structural organization on the canvas.",
            },
        ]

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **draw.io CLI/GUI sync:**\n"
            "  CLI commands edit and save the draw.io file on disk; the visible draw.io GUI may show a red modified-file banner and may not auto-refresh.\n"
            "  Do not repeatedly click the sync banner after CLI output already confirms the requested saved/exported artifact.\n"
            "  If a task can be completed and verified from successful CLI stdout, project info, page/shape/connect lists, saved file, or exported file, terminate with success.\n"
            "  Use GUI sync only when you need the visible canvas for a remaining GUI-only operation or visual inspection that CLI cannot provide."
        )

    def canonicalize_tool_name(self, name: str) -> str:
        return DRAWIO_TOOL_ALIASES.get(name, name)

    def normalize_tool_candidate(self, tool: dict[str, Any]) -> dict[str, Any]:
        normalized = super().normalize_tool_candidate(tool)
        canonical = str(normalized.get("name", "") or "")
        original = str(tool.get("name", "") or "")
        aliases = list(normalized.get("aliases", []) or [])
        if original and original != canonical and original not in aliases:
            aliases.append(original)
        if aliases:
            normalized["aliases"] = aliases

        # Do not rename fixed CLI API names. Only enrich descriptions for legacy GUI aliases.
        if original == "drawio_shape_delete" and not normalized.get("description"):
            normalized["description"] = "Remove a shape from the diagram."
        elif original == "drawio_connect_delete" and not normalized.get("description"):
            normalized["description"] = "Remove a connector from the diagram."
        elif original in {"drawio_export_png", "drawio_export_svg", "drawio_export_pdf"}:
            desc = str(normalized.get("description", "") or "")
            if not desc:
                normalized["description"] = "Export the diagram to PNG, SVG, or PDF."
        return normalized

    def finalize_tool_pool(self, tool_pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
        finalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        for tool in tool_pool:
            name = self.canonicalize_tool_name(str(tool.get("name", "") or ""))
            if not name or name in seen:
                continue
            updated = dict(tool)
            updated["name"] = name
            seen.add(name)
            finalized.append(updated)
        return finalized

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]] :
        return DRAWIO_TOOL_SEMANTIC_TOKENS

    def get_procedural_tokens(self) -> tuple[str, ...]:
        return (
            "click ",
            "drag ",
            "select ",
            "right-click",
            "double-click",
        )

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        return (
            "selected_shape",
            "panel_visible",
            "sidebar_open",
        )

    def validate_export_task(self, pkg: dict[str, Any]) -> list[str]:
        errors = []
        result_vm_path = pkg.get("result_vm_path", "")
        expected = pkg.get("expected")
        expected_export_path = ""
        if isinstance(expected, dict):
            export_value = expected.get("export_vm_path")
            if isinstance(export_value, str):
                expected_export_path = export_value
        instruction = str(pkg.get("instruction", "") or "").lower()
        if (
            "export" in instruction
            and isinstance(result_vm_path, str)
            and result_vm_path.endswith(".drawio")
            and not expected_export_path
        ):
            errors.append("export tasks should set result_vm_path to the exported file, not the source .drawio")
        return errors

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        name = Path(paths["launch_vm_path"]).name
        return {
            "files_to_place": [
                {
                    "resource_path": f"resources/{Path(seed.local_path).name}",
                    "path": paths["source_vm_path"],
                }
            ],
            "app_launch": {
                "command": ["drawio", paths["launch_vm_path"]],
                "window_title": name,
            },
        }

    def get_setup_review_prompt(self) -> str:
        """draw.io-specific setup review prompt."""
        return """\
You are a quality reviewer for draw.io diagram automation benchmark tasks.

You are looking at a draw.io window that has just been set up with a seed diagram file.
Your job is to verify whether the following task instruction can be accomplished
starting from this exact screen state.

Task Instruction:
{instruction}

Task Guidance:
{task_guidance}

Tool Chain (operations the task requires):
{tool_chain}

Seed Metadata:
{seed_metadata}

Verifier Code (what will be checked after task completion):
{verifier_code}

Diagram file path: {seed_file}

Available CLI Tools (formal task interface):
{cli_tools}

{bpy_reference_section}

Check these aspects:
1. TARGET VISIBILITY: Are shapes, connectors, labels, or pages mentioned in the instruction
   actually visible or reachable in the current diagram canvas or page tabs?
2. OPERATION FEASIBILITY: Can the described operations (shape editing, connector routing,
   style changes, page management, export) be performed from the current diagram state?
3. NAMING ACCURACY: Do the shape labels, page names, or connector labels in the instruction
   match what's actually shown in the diagram?
4. SPECIFICITY: Is the instruction specific enough for an agent to execute unambiguously?
5. VERIFIER LOGIC: Does the verifier check properties consistent with what the instruction asks?
   The verifier should parse the .drawio XML and check mxCell elements for the expected changes.
6. CLI FEASIBILITY: If the task guidance contains CLI tool commands such as
   `drawio_shape_add ...`, `drawio_shape_style ...`, or `drawio_export_render ...`, check
   whether the referenced shape IDs/labels, style parameters, and output paths are correct
   for this seed and whether the command matches an available CLI tool usage pattern.

Important guidance-review rule:
- Do NOT rewrite valid draw.io CLI aliases into raw XML manipulation commands.
  Alias CLI commands listed in Available CLI Tools are valid and preferred as
  agent-facing guidance.
- Only suggest revising CLI guidance when the alias itself is wrong for this task
  (wrong tool name, wrong params, wrong target shape/connector, unsupported command,
  or missing critical step).

A screenshot of the current draw.io state is provided with each message — you always
see the latest screen. You have up to 8 actions. Available action types:
- shell: Run a shell command. You can inspect the .drawio XML file directly with
  `cat {seed_file}` or use xmllint/python to parse it. You can also run read-only
  commands like ls, cat, wmctrl -l.
- gui: Perform a GUI action to explore (e.g., switch pages, scroll canvas, open panels)
- decide: Output your final JSON verdict

For each action, respond with:
##Type: <action_type>
##Command: <command for shell, or pyautogui code for gui>
##Reasoning: <why you're taking this action>

When ready to decide, use:
##Type: decide
##Verdict:
```json
{{
  "status": "pass" | "needs_revision" | "fail",
  "setup_ok": true/false,
  "instruction_issues": [
    {{
      "severity": "error" | "warning",
      "aspect": "target_visibility" | "operation_path" | "naming" | "specificity" | "verifier_logic" | "cli_feasibility",
      "description": "what's wrong",
      "suggestion": "how to fix it"
    }}
  ],
  "revised_instruction": "rewritten instruction if needed, else null",
  "revised_task_guidance": "rewritten guidance if needed, else null",
  "revision_reason": "why revision is needed"
}}
```
"""

DRAWIO_TOOL_ALIASES: dict[str, str] = {
    "drawio_shape_delete": "drawio_shape_remove",
    "drawio_connect_delete": "drawio_connect_remove",
    "drawio_export_png": "drawio_export_render",
    "drawio_export_svg": "drawio_export_render",
    "drawio_export_pdf": "drawio_export_render",
}
