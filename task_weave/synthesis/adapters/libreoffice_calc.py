"""LibreOffice Calc adapter for file-based synthesis."""

from __future__ import annotations

import json
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.seed_manifest import SeedRecord


_NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "meta": "urn:oasis:names:tc:opendocument:xmlns:meta:1.0",
    "dc": "http://purl.org/dc/elements/1.1/",
}


LIBREOFFICE_CALC_CLI_TOOL_NAMES = {
    "libreoffice_document_save",
    "libreoffice_document_info",
    "libreoffice_calc_list_sheets",
    "libreoffice_calc_get_cell",
    "libreoffice_calc_set_cell",
    "libreoffice_calc_add_sheet",
    "libreoffice_calc_rename_sheet",
    "libreoffice_export_presets",
    "libreoffice_export_preset_info",
    "libreoffice_export_render",
}

LIBREOFFICE_CALC_DISALLOWED_TOOL_NAMES = {
    "libreoffice_document_new",
    "libreoffice_document_open",
    "libreoffice_document_profiles",
    "libreoffice_document_json",
    "libreoffice_calc_remove_sheet",
    "libreoffice_writer_add_paragraph",
    "libreoffice_writer_add_heading",
    "libreoffice_writer_add_list",
    "libreoffice_writer_add_table",
    "libreoffice_writer_add_page_break",
    "libreoffice_writer_remove",
    "libreoffice_writer_list",
    "libreoffice_writer_set_text",
    "libreoffice_impress_add_slide",
    "libreoffice_impress_remove_slide",
    "libreoffice_impress_set_content",
    "libreoffice_impress_list_slides",
    "libreoffice_impress_add_element",
    "libreoffice_style_create",
    "libreoffice_style_modify",
    "libreoffice_style_apply",
    "libreoffice_style_remove",
    "libreoffice_session_status",
    "libreoffice_session_undo",
    "libreoffice_session_redo",
    "libreoffice_session_history",
}

LIBREOFFICE_CALC_DISALLOWED_GUI_TOOL_NAMES = {
    "navigate_to_sheet",
    "switch_to_sheet_by_name",
    "navigate_to_sheet_cell_and_inspect_formula",
    "fix_formula_error_cell",
    "update_assumption_and_verify_budget_impact",
}

LIBREOFFICE_CALC_DISALLOWED_GUI_PHRASES = (
    "formula error",
    "malformed formula",
    "assumptions sheet",
    "verify budget impact",
    "switches to that sheet",
    "switch the active view",
    "reads the formula",
)

LIBREOFFICE_CALC_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "libreoffice_document_save": ("save", "spreadsheet", "file"),
    "libreoffice_document_info": ("metadata", "info", "spreadsheet"),
    "libreoffice_calc_list_sheets": ("sheet", "list", "tabs"),
    "libreoffice_calc_get_cell": ("cell", "read", "inspect", "value"),
    "libreoffice_calc_set_cell": ("cell", "set", "value", "formula"),
    "libreoffice_calc_add_sheet": ("sheet", "add", "new", "tab"),
    "libreoffice_calc_rename_sheet": ("sheet", "rename", "tab"),
    "libreoffice_export_presets": ("export", "preset", "format", "list"),
    "libreoffice_export_preset_info": ("export", "preset", "info"),
    "libreoffice_export_render": ("export", "render", "pdf", "xlsx", "ods"),
}

LIBREOFFICE_CALC_SYNTHESIS_PROMPT = """\
You are designing a file-based desktop GUI benchmark task for LibreOffice Calc.

You are given:
- a specific seed spreadsheet file that will exist before the task starts
- screenshots from exploring this seed in LibreOffice Calc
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
1. The task must be grounded in this exact spreadsheet and its sheet names, headers, cell values, or formulas.
2. The instruction must be a natural user request that describes the desired final workbook, not a click-by-click recipe.
3. Prefer reliable spreadsheet edits: update specific cells, add formulas, append a small summary area, add or rename a sheet, apply simple visible formatting, create a small chart only when exploration evidence supports it, save, or export.
4. Optimize for reliability. Prefer tasks completable in 6-12 meaningful actions.
4a. Avoid tasks that require building a whole multi-column summary sheet row by row. If a summary sheet is needed, keep it to a header plus one or two explicit cells, or use CLI for direct cell writes.
5. Do not require guessed sheet indexes, hidden data, pixel-perfect chart placement, macros, pivot tables, external data links, or solver workflows.
6. The setup must stay light: only place the seed file and launch LibreOffice Calc.
7. The seed spreadsheet will already be open when the task starts. Do NOT ask the agent to open the file.
8. The evaluator must be Python code with entrypoint `verify(result, expected, **kwargs)`.
9. The verifier must parse the ODS zip with `zipfile` and `xml.etree.ElementTree`, inspect `content.xml`, and check meaningful spreadsheet properties such as sheet names, cell text, `office:value`, and `table:formula`.
10. The unchanged original seed file should score 0.0 or near 0.0.
11. Use the `result` argument as the path to inspect. Return 0.0 if the file is missing or malformed.
12. Result path policy:
    - Set `result_vm_path` to the edited `.ods` when the task asks to save the workbook.
    - Set `result_vm_path` to the exported artifact only when export is the main deliverable.
    - Use `expected.export_vm_path` only when the task explicitly asks for both the saved workbook and a separate export.
13. LibreOffice CLI policy:
    - Full commands use `/home/user/.local/bin/cli-anything-libreoffice --json --project "<current .ods path>" ...`.
    - Allowed CLI helpers are sheet listing, cell inspection, setting explicit cell values/formulas, appending or renaming sheets, saving, and exporting.
    - `calc add-sheet` is append-only. Do not include `--position`, do not ask for exact sheet-tab placement, and do not make success depend on a guessed sheet index.
    - When a sheet index is required for `get-cell`, `set-cell`, or `rename-sheet`, use an index that follows directly from the seed metadata or a fresh `calc list-sheets` output.
    - Do not use CLI for deleting sheets, undo/history, reopening/reverting, or broad formatting.
    - Do not mention or search for `.lo-cli.json` files.
14. `task_guidance` should be short and useful. It may name likely sheet/cell anchors and one fallback, but it must not contradict the instruction.

Return ONLY one JSON block in this shape:
```json
{
  "instruction": "natural language task that starts from an already-open spreadsheet",
  "why_this_task_fits_this_seed": "one concise sentence",
  "seed_id": "seed identifier",
  "seed_resource": {
    "local_path": "resources/spreadsheet.ods",
    "vm_path": "/home/user/Documents/spreadsheet.ods",
    "format": "ods"
  },
  "light_setup_spec": {
    "files_to_place": [
      {
        "resource_path": "resources/spreadsheet.ods",
        "path": "/home/user/Documents/spreadsheet.ods"
      }
    ],
    "app_launch": {
      "command": ["libreoffice", "--calc", "/home/user/Documents/spreadsheet.ods"],
      "window_title": "spreadsheet.ods"
    }
  },
  "evaluator": {
    "kind": "python_verifier",
    "entrypoint": "verify"
  },
  "verifier_code": "import os\\nimport zipfile\\nimport xml.etree.ElementTree as ET\\n\\ndef verify(result, expected, **kwargs) -> float:\\n    if not result or not os.path.exists(result):\\n        return 0.0\\n    return 0.0",
  "task_guidance": "optional short guidance",
  "result_vm_path": "/home/user/Documents/spreadsheet.ods",
  "expected": {
    "type": "rule",
    "rules": {}
  },
  "snapshot": "desktop",
  "source": "file_based_synthesis",
  "related_apps": ["libreoffice_calc"]
}
```
"""


def _cell_text(cell: ET.Element) -> str:
    return " ".join("".join(cell.itertext()).split())


def _cell_value(cell: ET.Element) -> str:
    text = _cell_text(cell)
    if text:
        return text
    for key in ("value", "string-value", "date-value", "time-value", "boolean-value"):
        value = cell.get(f"{{{_NS['office']}}}{key}")
        if value not in (None, ""):
            return str(value)
    return ""


def _cell_formula(cell: ET.Element) -> str:
    return cell.get(f"{{{_NS['table']}}}formula", "") or ""


def _repeat_count(element: ET.Element, attr: str, cap: int) -> int:
    raw = element.get(f"{{{_NS['table']}}}{attr}", "1")
    try:
        return max(1, min(int(raw), cap))
    except ValueError:
        return 1


def _column_name(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        name = chr(ord("A") + rem) + name
    return name


def _parse_calc_metadata(file_path: str) -> dict[str, Any]:
    path = Path(file_path)
    result: dict[str, Any] = {
        "introspection_source": "ods_zip",
        "doc_type": "calc",
        "format": path.suffix.lower().lstrip("."),
        "file_size": path.stat().st_size,
    }
    if path.suffix.lower() != ".ods":
        return result

    try:
        with zipfile.ZipFile(path, "r") as zf:
            result["zip_entries"] = len(zf.namelist())
            root = ET.fromstring(zf.read("content.xml"))
            sheets = []
            anchors = []
            for sheet_index, sheet in enumerate(root.findall(".//table:table", _NS)):
                name = sheet.get(f"{{{_NS['table']}}}name", f"Sheet{sheet_index + 1}")
                preview_rows: list[list[str]] = []
                formulas: list[dict[str, str]] = []
                non_empty_cells = 0
                max_cols = 0
                expanded_row_index = 0

                for row in sheet.findall("table:table-row", _NS):
                    row_repeat = _repeat_count(row, "number-rows-repeated", 200)
                    cells = row.findall("table:table-cell", _NS)
                    expanded_cells: list[str] = []
                    col_index = 0
                    row_has_content = False

                    for cell in cells:
                        col_repeat = _repeat_count(cell, "number-columns-repeated", 40)
                        value = _cell_value(cell)
                        formula = _cell_formula(cell)
                        for _ in range(col_repeat):
                            if value or formula:
                                non_empty_cells += row_repeat
                                row_has_content = True
                                if formula and len(formulas) < 20:
                                    formulas.append({
                                        "cell": f"{_column_name(col_index)}{expanded_row_index + 1}",
                                        "formula": formula,
                                        "display": value,
                                    })
                            expanded_cells.append(value)
                            col_index += 1

                    if row_has_content:
                        max_cols = max(max_cols, len(expanded_cells))
                        if len(preview_rows) < 8:
                            preview_rows.append(expanded_cells[:12])
                    expanded_row_index += row_repeat

                headers = preview_rows[0] if preview_rows else []
                sheet_info = {
                    "name": name,
                    "row_count": expanded_row_index,
                    "column_count": max_cols,
                    "headers": headers,
                    "preview_rows": preview_rows,
                    "non_empty_cells_estimate": non_empty_cells,
                }
                if formulas:
                    sheet_info["formulas"] = formulas
                sheets.append(sheet_info)
                if name:
                    anchors.append(f"sheet: {name}")
                if headers:
                    anchors.append(f"{name} headers: " + " / ".join(headers[:6]))

            result["sheet_count"] = len(sheets)
            result["sheets"] = sheets
            result["editable_anchors"] = anchors[:20]

            if "meta.xml" in zf.namelist():
                meta_root = ET.fromstring(zf.read("meta.xml"))
                meta = meta_root.find("office:meta", _NS)
                if meta is not None:
                    title = meta.find("dc:title", _NS)
                    if title is not None and title.text:
                        result["title"] = title.text
                    creator = meta.find("meta:initial-creator", _NS)
                    if creator is not None and creator.text:
                        result["creator"] = creator.text
    except (zipfile.BadZipFile, ET.ParseError, KeyError, OSError) as exc:
        result["parse_error"] = str(exc)
    return result


@register_adapter
class LibreOfficeCalcAdapter(AppAdapter):
    """Adapter for LibreOffice Calc spreadsheets."""

    name = "libreoffice_calc"
    supported_formats = ["ods", "xlsx", "xls", "csv"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{seed.seed_id}.json"
        meta = _parse_calc_metadata(seed.local_path)
        output_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        name = Path(seed.local_path).name
        vm_path = f"/home/user/Documents/{name}"
        return {"source_vm_path": vm_path, "launch_vm_path": vm_path}

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        ok = vm.upload_file(seed.local_path, paths["source_vm_path"])
        if not ok:
            raise RuntimeError(f"Failed to upload seed to VM: {seed.local_path}")
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        return (
            "DISPLAY=:0 libreoffice --calc "
            "'--accept=socket,host=localhost,port=2002;urp;StarOffice.ServiceManager' "
            f"--norestore '{vm_paths['launch_vm_path']}' > /tmp/libreoffice_calc.log 2>&1 &"
        )

    def get_post_launch_commands(self, seed: SeedRecord, vm_paths: dict[str, str]) -> list[str]:
        return [
            (
                "DISPLAY=:0 gsettings set com.ubuntu.update-notifier no-show-notifications true >/dev/null 2>&1 || true; "
                "DISPLAY=:0 gsettings set com.ubuntu.update-notifier regular-auto-launch-interval 0 >/dev/null 2>&1 || true; "
                "pkill -f update-manager || true; "
                "pkill -f update-notifier || true"
            )
        ]

    def build_kill_cmd(self) -> str:
        return "pkill -f soffice || true"

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        return (
            f"Explore this LibreOffice Calc spreadsheet: {seed.seed_id}. "
            f"File: {vm_paths['launch_vm_path']}. Focus on sheet names, visible tables, "
            "headers, formulas, editable cells, formatting controls, chart options, save, and export."
        )

    def get_app_description(self) -> str:
        return (
            "LibreOffice Calc is a spreadsheet application for workbooks with sheets, "
            "cells, formulas, ranges, formatting, charts, and export to formats such as PDF and ODS. "
            "ODF spreadsheets are .ods ZIP archives containing content.xml with sheets, cells, values, and formulas."
        )

    def get_app_launch_wait(self) -> float:
        return 12.0

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        return [
            {
                "name": "calc_sheet_structure",
                "prompt": (
                    "Goal: explore the workbook structure and data anchors.\n"
                    "Prioritize these UI states and actions:\n"
                    "- Identify all sheet tabs and the active sheet\n"
                    "- Inspect headers, row labels, numeric columns, and existing formulas\n"
                    "- Locate natural cells or ranges for summary values, notes, and formulas\n"
                    "- Use CLI only for sheet/cell inspection when helpful\n"
                    "Target tool families:\n"
                    "- libreoffice_calc_list_sheets\n"
                    "- libreoffice_calc_get_cell\n"
                    "- libreoffice_document_info"
                ),
            },
            {
                "name": "calc_editing_operations",
                "prompt": (
                    "Goal: try reliable Calc editing workflows on the open spreadsheet.\n"
                    "Prioritize these UI states and actions:\n"
                    "- Enter a value or formula in an explicit cell\n"
                    "- Add a compact summary row or note column grounded in existing headers\n"
                    "- Add or rename a sheet when the seed naturally supports an extra summary tab\n"
                    "- Apply simple visible formatting through the GUI when needed\n"
                    "- Do not delete sheets or require guessed ranges\n"
                    "Target tool families:\n"
                    "- libreoffice_calc_set_cell\n"
                    "- libreoffice_calc_add_sheet\n"
                    "- libreoffice_calc_rename_sheet\n"
                    "- format_cell_selection"
                ),
            },
            {
                "name": "calc_save_export",
                "prompt": (
                    "Goal: explore Calc save and export workflows.\n"
                    "Prioritize these UI states and actions:\n"
                    "- Save the edited ODS workbook\n"
                    "- Export to PDF only when the task explicitly asks for an exported artifact\n"
                    "- Verify exported files are created at expected paths\n"
                    "Target tool families:\n"
                    "- libreoffice_document_save\n"
                    "- libreoffice_export_presets\n"
                    "- libreoffice_export_render"
                ),
            },
        ]

    def get_synthesis_prompt(self) -> str:
        return LIBREOFFICE_CALC_SYNTHESIS_PROMPT

    def get_cli_registry(self) -> list[dict[str, Any]]:
        from task_weave.synthesis.cli_tools import load_cli_registry

        return [
            tool for tool in load_cli_registry("libreoffice_calc")
            if tool.get("name") in LIBREOFFICE_CALC_CLI_TOOL_NAMES
        ]

    def get_gui_whitelist(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "format_cell_selection",
                "match": ["bold", "cell color", "number format", "currency", "percent"],
                "description": "Apply simple formatting to selected Calc cells through the toolbar or Format menu.",
            },
            {
                "name": "insert_chart",
                "match": ["insert", "chart", "graph"],
                "description": "Insert a chart from a selected Calc range when chart controls are visible.",
            },
        ]

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **LibreOffice Calc CLI guidance:**\n"
            "  The seed spreadsheet is already open in the GUI, and the same ODS path is the CLI project path. "
            "Do not use File > Open or a file picker for the seed; if the window is hidden, refocus the existing Calc window. "
            "Good CLI helpers are `calc list-sheets`, `calc get-cell`, `calc set-cell`, append-only `calc add-sheet`, "
            "`calc rename-sheet`, `document save`, and `export render`. "
            "Do not pass `--position` to `calc add-sheet`; use GUI if exact tab placement matters. "
            "Do not use CLI to delete sheets, undo/history, reopen, reload, revert, or look for sidecar files."
        )

    def finalize_tool_pool(self, tool_pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
        finalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        for tool in tool_pool:
            name = self.canonicalize_tool_name(str(tool.get("name", "") or ""))
            if not name or name in seen or name in LIBREOFFICE_CALC_DISALLOWED_TOOL_NAMES:
                continue
            text = f"{name} {tool.get('description', '')} {tool.get('usage', '')}".lower()
            if name in LIBREOFFICE_CALC_DISALLOWED_GUI_TOOL_NAMES:
                continue
            if not name.startswith("libreoffice_") and any(phrase in text for phrase in LIBREOFFICE_CALC_DISALLOWED_GUI_PHRASES):
                continue
            updated = dict(tool)
            updated["name"] = name
            seen.add(name)
            finalized.append(updated)
        return finalized

    def canonicalize_tool_name(self, name: str) -> str:
        return name

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return LIBREOFFICE_CALC_TOOL_SEMANTIC_TOKENS

    def get_procedural_tokens(self) -> tuple[str, ...]:
        return ("click ", "drag ", "select ", "right-click", "double-click", "press ctrl")

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        return ("cursor_position", "selection_active", "dialog_visible", "active_cell")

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
            and result_vm_path.endswith(".ods")
            and not expected_export_path
        ):
            errors.append("export tasks should set result_vm_path to the exported file, not the source ODS workbook")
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
                "command": ["libreoffice", "--calc", paths["launch_vm_path"]],
                "window_title": name,
            },
        }

    def get_setup_review_prompt(self) -> str:
        return """\
You are a quality reviewer for LibreOffice Calc spreadsheet automation benchmark tasks.

You are looking at a LibreOffice Calc window that has just been set up with a seed workbook.
Verify whether the task can be accomplished starting from this exact screen state.

Task Instruction:
{instruction}

Task Guidance:
{task_guidance}

Tool Chain:
{tool_chain}

Seed Metadata:
{seed_metadata}

Verifier Code:
{verifier_code}

Spreadsheet file path: {seed_file}

Available CLI Tools:
{cli_tools}

{bpy_reference_section}

Check these aspects:
1. WORKBOOK STATE: Is the expected spreadsheet open in Calc?
2. OPERATION FEASIBILITY: Are the requested cell, formula, sheet, formatting, save, or export operations feasible?
3. CONTENT ACCURACY: Do referenced sheet names, headers, ranges, and cells match the workbook?
4. SPECIFICITY: Is the instruction unambiguous without requiring guessed ranges?
5. VERIFIER LOGIC: Does the verifier parse content.xml and check properties matching the instruction?
6. CLI FEASIBILITY: If CLI commands are mentioned, do they use the current .ods path and supported Calc commands?

A screenshot of the current Calc state is provided with each message.
Use shell for read-only inspection, gui for exploration, and decide for the final JSON verdict.
"""
