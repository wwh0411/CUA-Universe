"""LibreOffice application adapter for file-based synthesis."""

from __future__ import annotations

import json
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.seed_manifest import SeedRecord


# ---------------------------------------------------------------------------
# LibreOffice introspection helpers
# ---------------------------------------------------------------------------

# ODF namespaces
_NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "presentation": "urn:oasis:names:tc:opendocument:xmlns:presentation:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
    "meta": "urn:oasis:names:tc:opendocument:xmlns:meta:1.0",
    "dc": "http://purl.org/dc/elements/1.1/",
}


def _detect_doc_type(file_path: str) -> str:
    """Detect document type from file extension."""
    ext = Path(file_path).suffix.lower()
    if ext in (".odt", ".docx", ".doc"):
        return "writer"
    elif ext in (".ods", ".xlsx", ".xls", ".csv"):
        return "calc"
    elif ext in (".odp", ".pptx", ".ppt"):
        return "impress"
    return "unknown"


def _parse_odf_metadata(file_path: str) -> dict[str, Any]:
    """Parse an ODF file (.odt/.ods/.odp) and extract structural metadata."""
    result: dict[str, Any] = {
        "introspection_source": "odf_zip",
        "doc_type": _detect_doc_type(file_path),
    }

    ext = Path(file_path).suffix.lower()

    # Non-ODF formats: minimal metadata
    if ext not in (".odt", ".ods", ".odp"):
        result["format"] = ext.lstrip(".")
        result["file_size"] = Path(file_path).stat().st_size
        return result

    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            names = zf.namelist()
            result["zip_entries"] = len(names)

            # Parse content.xml for structure
            if "content.xml" in names:
                content_xml = zf.read("content.xml")
                tree = ET.fromstring(content_xml)
                body = tree.find("office:body", _NS)

                if body is not None:
                    # Writer document
                    text_body = body.find("office:text", _NS)
                    if text_body is not None:
                        paragraphs = text_body.findall(".//text:p", _NS)
                        headings = text_body.findall(".//text:h", _NS)
                        tables = text_body.findall(".//table:table", _NS)
                        lists = text_body.findall(".//text:list", _NS)
                        result["paragraph_count"] = len(paragraphs)
                        result["heading_count"] = len(headings)
                        result["table_count"] = len(tables)
                        result["list_count"] = len(lists)
                        all_paragraph_texts = [
                            " ".join("".join(p.itertext()).split())
                            for p in paragraphs
                        ]
                        all_paragraph_texts = [text for text in all_paragraph_texts if text]

                        heading_texts = [
                            " ".join("".join(h.itertext()).split())
                            for h in headings
                        ]
                        heading_texts = [text for text in heading_texts if text]
                        result["headings"] = heading_texts
                        if all_paragraph_texts:
                            result["document_type"] = "LibreOffice Writer document"
                            result["document_title"] = all_paragraph_texts[0]
                            if len(all_paragraph_texts) > 1:
                                result["document_subtitle"] = all_paragraph_texts[1]
                            body_candidates = [
                                text
                                for text in all_paragraph_texts[2:]
                                if text not in heading_texts and len(text) >= 45
                            ]
                            if body_candidates:
                                result["content_summary"] = body_candidates[0]
                            elif len(all_paragraph_texts) > 2:
                                result["content_summary"] = all_paragraph_texts[2]
                            result["paragraph_preview"] = all_paragraph_texts[:10]

                        table_previews = []
                        for table_idx, table in enumerate(tables[:3], start=1):
                            rows = []
                            for row in table.findall("table:table-row", _NS):
                                cells = []
                                for cell in row.findall("table:table-cell", _NS):
                                    cell_text = " ".join("".join(cell.itertext()).split())
                                    if cell_text:
                                        cells.append(cell_text)
                                if cells:
                                    rows.append(cells)
                                if len(rows) >= 4:
                                    break
                            if rows:
                                table_previews.append({"table_index": table_idx, "rows": rows})
                        if table_previews:
                            result["table_previews"] = table_previews
                            anchors = heading_texts[:6]
                            for preview in table_previews:
                                rows = preview.get("rows") or []
                                if rows:
                                    anchors.append("table: " + " / ".join(rows[0][:4]))
                            result["editable_anchors"] = anchors[:8]

                    # Calc document
                    spreadsheet = body.find("office:spreadsheet", _NS)
                    if spreadsheet is not None:
                        sheets = spreadsheet.findall("table:table", _NS)
                        sheet_info = []
                        for s in sheets[:20]:
                            name = s.get(f"{{{_NS['table']}}}name", "")
                            rows = s.findall("table:table-row", _NS)
                            sheet_info.append({"name": name, "row_count": len(rows)})
                        result["sheet_count"] = len(sheets)
                        result["sheets"] = sheet_info

                    # Impress document
                    presentation = body.find("office:presentation", _NS)
                    if presentation is not None:
                        pages = presentation.findall("draw:page", _NS)
                        slide_info = []
                        for p in pages[:50]:
                            name = p.get(f"{{{_NS['draw']}}}name", "")
                            frames = p.findall(".//draw:frame", _NS)
                            slide_info.append({"name": name, "frame_count": len(frames)})
                        result["slide_count"] = len(pages)
                        result["slides"] = slide_info

            # Parse meta.xml for document metadata
            if "meta.xml" in names:
                meta_xml = zf.read("meta.xml")
                meta_tree = ET.fromstring(meta_xml)
                meta_el = meta_tree.find("office:meta", _NS)
                if meta_el is not None:
                    title = meta_el.find("dc:title", _NS)
                    if title is not None and title.text:
                        result["title"] = title.text
                    creator = meta_el.find("meta:initial-creator", _NS)
                    if creator is not None and creator.text:
                        result["creator"] = creator.text
                    page_count = meta_el.find("meta:document-statistic", _NS)
                    if page_count is not None:
                        stats = dict(page_count.attrib)
                        result["document_statistics"] = stats

    except (zipfile.BadZipFile, ET.ParseError, KeyError):
        result["parse_error"] = True

    return result


# ---------------------------------------------------------------------------
# LibreOffice synthesis prompt
# ---------------------------------------------------------------------------

LIBREOFFICE_SYNTHESIS_PROMPT = """\
You are designing a file-based desktop GUI benchmark task for LibreOffice.

You are given:
- a specific seed document file that will exist before the task starts
- screenshots from exploring this seed in LibreOffice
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
1. The task must be grounded in this exact seed document file.
2. The instruction must read like a natural user request.
2a. The instruction must describe the desired final result, not a click-by-click recipe. Put operational hints in `task_guidance`, not in `instruction`.
3. The task must require the given tool chain in order.
3a. Tool-chain fidelity is mandatory: every tool in `Tool chain` must correspond to a required part of the final task, and the `task_guidance` must tell the agent how to use that tool.
3a1. For each `mode: "cli"` tool or each tool whose name starts with `libreoffice_`, `task_guidance` MUST include an exact backticked registry-alias command using that tool name, such as `libreoffice_writer_list` or `libreoffice_document_save`. Do not write raw `/home/user/.local/bin/cli-anything-libreoffice ...` shell commands in task guidance.
3a2. Do not downgrade a CLI tool-chain step into a GUI-only instruction. If the tool chain contains `libreoffice_writer_add_heading`, `libreoffice_writer_add_paragraph`, `libreoffice_writer_add_list`, `libreoffice_writer_add_page_break`, `libreoffice_document_save`, or `libreoffice_export_render`, make those operations CLI-primary in `task_guidance`, not optional alternatives.
3a3. If a CLI tool in the chain can only append at the end of the document, design the task so that end-of-document append is exactly the desired final result.
3a4. If a GUI tool is also in the chain, use it for the remaining GUI-only operation after the CLI-supported operations.
3a5. Do not expose abstract GUI tool-chain names such as `insert_table_column`, `apply_heading_style`, `insert_cross_reference`, or `update_document_metadata` to the agent. Describe those parts as concrete LibreOffice GUI menu/dialog steps.
3b. Prefer tasks that use one or two coherent edits directly supported by the seed metadata.
3c. Optimize for reliability — prefer tasks completable in 6-10 actions.
3d. Prefer concrete operations: add/edit paragraphs, format text, manage sheets, add slides, create tables, apply styles, export.
3e. Avoid tasks requiring pixel-perfect positioning unless clearly supported by evidence.
3f. Every task must end in at least one persistent file change (not just selection or view change).
4. The setup must stay light: only place the seed file and launch LibreOffice.
5. The evaluator must be a Python verifier with entrypoint `verify`.
6. The verifier must check meaningful properties of the final document.
6a. For Writer (.odt): parse the ODF zip, inspect content.xml for paragraphs, headings, styles, tables.
6b. For Calc (.ods): parse content.xml for sheet names, cell values, formulas.
6c. For Impress (.odp): parse content.xml for slide count, text frames, titles.
6d. Prefer a small verification rubric with 3-5 explicit checks and partial credit.
6e. The unchanged original seed file should score 0.0 or near 0.0.
6f. Result path policy:
    - Treat the instruction as the primary contract. Do not make the user-facing task awkward just to satisfy a verifier path.
    - Set `result_vm_path` to the primary final artifact requested by the task. It may be the edited ODT/ODS/ODP, or an exported PDF/HTML/TXT when the export is the main deliverable.
    - Use `expected.export_vm_path` only when the task explicitly asks for both a saved editable document and a separate exported copy.
    - Never tell the user to "save the exported file" with an editable-document extension such as .odt/.ods/.odp.
7. The verifier code will be executed by normal `python3` on the VM. Use `zipfile` + `xml.etree.ElementTree` for ODF parsing.
7a. Good pattern: open the ODF as zip, parse content.xml, check elements.
7b. The verifier should handle errors gracefully and return 0.0 if the file is missing or malformed.
8. The verifier must stay consistent with the task contract.
8a. Use the `result` argument as the path to inspect.
8b. Good verifier pattern:
    `if not result or not os.path.exists(result): return 0.0`
    `with zipfile.ZipFile(result) as zf: content = zf.read("content.xml")`
9. Keep the setup deterministic.
10. The seed file will already be open in LibreOffice when the task starts. Do NOT ask the agent to open the file.
11. The LibreOffice CLI accepts the same registry-alias command names listed below. The runner expands aliases such as `libreoffice_writer_list` against the already-open ODT/ODS/ODP file.
11a. Do not write raw `/home/user/.local/bin/cli-anything-libreoffice ...` commands, raw `document json` inspection, session/history commands, or sidecar-project inspection in `task_guidance`.
11b. Treat the LibreOffice CLI as the primary method for operations it supports. Good CLI-primary uses are: `writer list` or `document info` for structure inspection, appending a new heading/paragraph/list/page break at the document end, saving, and exporting.
11c. Do NOT use CLI for operations that require changing or removing existing content, editing table rows or cells, applying styles to an existing paragraph, undo/history, or precise placement after a named section/table. Make those steps GUI-only.
11d. Do NOT design tasks that require the agent to guess numeric `--position` indexes. If exact placement matters, make the GUI workflow primary. If CLI appending is used, the task must accept the new content appearing at the end of the document.
11e. If the tool chain contains `libreoffice_writer_add_heading`, `libreoffice_writer_add_paragraph`, `libreoffice_writer_add_list`, or `libreoffice_writer_add_page_break`, phrase the task as adding a final section, final note, appendix, or end-of-document content. Do not ask for that CLI-added content to appear after a named heading, after a table, or inside an existing section.
11f. Do not include a CLI fallback that changes placement semantics. For example, do not combine "after Decision Matrix" with a fallback that appends to the end.
11g. Do not include recovery or synchronization fallback text involving undo/history, reload, reopen, or revert. The seed document is already open; the agent can continue in the GUI and save/export when done.
11h. Do not mention or search for `.lo-cli.json` files.
11i. For `writer add-list`, pass each list item as a separate `--items` argument. Good: `writer add-list --items "First item" --items "Second item" --items "Third item" --style bullet`. Bad: `--items "First item|Second item|Third item"` or one quoted string joined by semicolons/newlines.
12. The task guidance should make the task easier:
12a. Mention the likely first anchor (which element to select), likely menus/panels, and one fallback.
12a1. If any CLI tools are in the tool chain, start `task_guidance` with the CLI steps that should be executed first. Avoid phrases such as "CLI alternative", "if CLI is preferred", or "or use CLI" for tool-chain CLI tools.
12b. Keep `instruction` concise and outcome-focused.

Return ONLY one JSON block in this shape:
```json
{
  "instruction": "natural language task that starts from an already-open document",
  "why_this_task_fits_this_seed": "one concise sentence",
  "seed_id": "seed identifier",
  "seed_resource": {
    "local_path": "resources/document.odt",
    "vm_path": "/home/user/Documents/document.odt",
    "format": "odt"
  },
  "light_setup_spec": {
    "files_to_place": [
      {
        "resource_path": "resources/document.odt",
        "path": "/home/user/Documents/document.odt"
      }
    ],
    "app_launch": {
      "command": ["libreoffice", "--writer", "/home/user/Documents/document.odt"],
      "window_title": "document.odt"
    }
  },
  "evaluator": {
    "kind": "python_verifier",
    "entrypoint": "verify"
  },
  "verifier_code": "import os\\nimport zipfile\\nimport xml.etree.ElementTree as ET\\n\\ndef verify(result, expected, **kwargs) -> float:\\n    if not result or not os.path.exists(result):\\n        return 0.0\\n    # parse and check\\n    return 0.0",
  "task_guidance": "optional short guidance",
  "result_vm_path": "/home/user/Documents/document.odt",
  "expected": {
    "type": "rule",
    "rules": {}
  },
  "snapshot": "desktop",
  "source": "file_based_synthesis",
  "related_apps": ["libreoffice"]
}
```
"""

# ---------------------------------------------------------------------------
# LibreOffice tool semantic tokens
# ---------------------------------------------------------------------------

LIBREOFFICE_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    # Document management
    "libreoffice_document_new": ("new", "create", "document", "file"),
    "libreoffice_document_open": ("open", "document", "file"),
    "libreoffice_document_save": ("save", "document", "file"),
    "libreoffice_document_info": ("metadata", "info", "document", "summary"),
    "libreoffice_document_profiles": ("profile", "page", "template"),
    "libreoffice_document_json": ("json", "raw", "project"),
    # Writer
    "libreoffice_writer_add_paragraph": ("paragraph", "text", "add", "write"),
    "libreoffice_writer_add_heading": ("heading", "title", "add", "level"),
    "libreoffice_writer_add_list": ("list", "bullet", "number", "items"),
    "libreoffice_writer_add_table": ("table", "rows", "cols", "add"),
    "libreoffice_writer_table_list": ("table", "list", "inspect", "preview"),
    "libreoffice_writer_table_insert_row": ("table", "row", "insert", "add"),
    "libreoffice_writer_table_set_cell": ("table", "cell", "set", "edit"),
    "libreoffice_writer_table_set_row_background": ("table", "row", "background", "color"),
    "libreoffice_writer_add_page_break": ("page break", "break", "new page"),
    "libreoffice_writer_remove": ("remove", "delete", "content"),
    "libreoffice_writer_list": ("list", "content", "items", "structure"),
    "libreoffice_writer_set_text": ("edit", "text", "replace", "set"),
    # Calc
    "libreoffice_calc_add_sheet": ("sheet", "add", "new", "tab"),
    "libreoffice_calc_remove_sheet": ("sheet", "remove", "delete", "tab"),
    "libreoffice_calc_rename_sheet": ("sheet", "rename", "tab"),
    "libreoffice_calc_set_cell": ("cell", "set", "value", "formula"),
    "libreoffice_calc_get_cell": ("cell", "get", "read", "value"),
    "libreoffice_calc_list_sheets": ("sheet", "list", "tabs"),
    # Impress
    "libreoffice_impress_add_slide": ("slide", "add", "new", "page"),
    "libreoffice_impress_remove_slide": ("slide", "remove", "delete"),
    "libreoffice_impress_set_content": ("slide", "content", "title", "edit"),
    "libreoffice_impress_list_slides": ("slide", "list", "pages"),
    "libreoffice_impress_add_element": ("element", "text box", "add", "position"),
    # Style
    "libreoffice_style_create": ("style", "create", "new", "format"),
    "libreoffice_style_modify": ("style", "modify", "change", "format"),
    "libreoffice_style_list": ("style", "list", "formats"),
    "libreoffice_style_apply": ("style", "apply", "format"),
    "libreoffice_style_remove": ("style", "remove", "delete"),
    # Export
    "libreoffice_export_presets": ("export", "preset", "format", "list"),
    "libreoffice_export_preset_info": ("export", "preset", "info", "details"),
    "libreoffice_export_render": ("export", "render", "pdf", "html", "odt"),
    # Session
    "libreoffice_session_status": ("session", "status", "project"),
    "libreoffice_session_undo": ("undo", "revert"),
    "libreoffice_session_redo": ("redo", "repeat"),
    "libreoffice_session_history": ("history", "undo", "redo", "log"),
}

LIBREOFFICE_WRITER_CLI_TOOL_NAMES = {
    "libreoffice_document_save",
    "libreoffice_document_info",
    "libreoffice_writer_add_paragraph",
    "libreoffice_writer_add_heading",
    "libreoffice_writer_add_list",
    "libreoffice_writer_table_list",
    "libreoffice_writer_table_insert_row",
    "libreoffice_writer_table_set_cell",
    "libreoffice_writer_table_set_row_background",
    "libreoffice_writer_add_page_break",
    "libreoffice_writer_list",
    "libreoffice_style_list",
    "libreoffice_export_presets",
    "libreoffice_export_preset_info",
    "libreoffice_export_render",
}

LIBREOFFICE_WRITER_ALIAS_USAGE = {
    "libreoffice_document_save": "libreoffice_document_save [<path>]",
    "libreoffice_document_info": "libreoffice_document_info",
    "libreoffice_writer_add_paragraph": "libreoffice_writer_add_paragraph --text <text> [--font-size <text>] [--bold] [--italic] [--alignment <left|center|right|justify>]",
    "libreoffice_writer_add_heading": "libreoffice_writer_add_heading --text <text> --level <int>",
    "libreoffice_writer_add_list": "libreoffice_writer_add_list --items <text> [--items <text> ...] [--style <bullet|number>]",
    "libreoffice_writer_table_list": "libreoffice_writer_table_list",
    "libreoffice_writer_table_insert_row": "libreoffice_writer_table_insert_row <table_index> [--after-row <int>] [--value <text> ...]",
    "libreoffice_writer_table_set_cell": "libreoffice_writer_table_set_cell <table_index> <row> <col> <text>",
    "libreoffice_writer_table_set_row_background": "libreoffice_writer_table_set_row_background <table_index> <row> --color <hex>",
    "libreoffice_writer_add_page_break": "libreoffice_writer_add_page_break",
    "libreoffice_writer_list": "libreoffice_writer_list",
    "libreoffice_style_list": "libreoffice_style_list",
    "libreoffice_export_presets": "libreoffice_export_presets",
    "libreoffice_export_preset_info": "libreoffice_export_preset_info <name>",
    "libreoffice_export_render": "libreoffice_export_render <output_path> [--preset <text>] [--overwrite]",
}

LIBREOFFICE_DISALLOWED_SYNTHESIS_TOOL_NAMES = {
    "libreoffice_document_new",
    "libreoffice_document_open",
    "libreoffice_document_profiles",
    "libreoffice_document_json",
    "libreoffice_writer_remove",
    "libreoffice_writer_set_text",
    "libreoffice_writer_add_table",
    "libreoffice_style_create",
    "libreoffice_style_modify",
    "libreoffice_style_apply",
    "libreoffice_style_remove",
    "libreoffice_session_status",
    "libreoffice_session_undo",
    "libreoffice_session_redo",
    "libreoffice_session_history",
}

LIBREOFFICE_NON_WRITER_TOOL_NAME_TOKENS = (
    "object_",
    "material_",
    "modifier_",
    "camera_",
    "light_",
    "animation_",
    "viewport",
    "render_scene",
    "edit_mode",
    "local_view",
    "shading_workspace",
    "collection",
    "gltf",
)

LIBREOFFICE_NON_WRITER_TEXT_TOKENS = (
    "blender",
    "3d viewport",
    "3d primitive",
    "mesh editing",
    "shader editor",
    "numpad",
)


# ---------------------------------------------------------------------------
# LibreOfficeAdapter class
# ---------------------------------------------------------------------------

LIBREOFFICE_TOOL_ALIASES: dict[str, str] = {}


@register_adapter
class LibreOfficeAdapter(AppAdapter):
    """Adapter for LibreOffice (Writer, Calc, Impress)."""

    name = "libreoffice"
    supported_formats = ["odt", "ods", "odp", "docx", "xlsx", "pptx", "csv"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{seed.seed_id}.json"

        meta = _parse_odf_metadata(seed.local_path)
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
        doc_type = _detect_doc_type(seed.local_path)
        component_flag = {
            "writer": "--writer",
            "calc": "--calc",
            "impress": "--impress",
        }.get(doc_type, "")
        return (
            f"DISPLAY=:0 libreoffice {component_flag} "
            f"'--accept=socket,host=localhost,port=2002;urp;StarOffice.ServiceManager' "
            f"--norestore "
            f"'{vm_paths['launch_vm_path']}' > /tmp/libreoffice.log 2>&1 &"
        )

    def build_kill_cmd(self) -> str:
        return "pkill -f soffice || true"

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        doc_type = _detect_doc_type(seed.local_path)
        return (
            f"Explore this LibreOffice {doc_type} document: {seed.seed_id}. "
            f"File: {vm_paths['launch_vm_path']}. "
            f"Focus on document structure (content elements, formatting, styles), "
            f"editing opportunities such as adding/modifying text, tables, sheets, "
            f"slides, applying styles, and export capabilities."
        )

    def get_app_description(self) -> str:
        return (
            "LibreOffice — open-source office suite. "
            "Writer: word processing with paragraphs, headings, lists, tables, styles. "
            "Calc: spreadsheets with sheets, cells, formulas. "
            "Impress: presentations with slides, text frames, elements. "
            "Key features: content editing, style management, export to PDF/HTML/ODF. "
            "File formats: ODF (.odt/.ods/.odp) — ZIP archives containing content.xml."
        )

    def get_app_launch_wait(self) -> float:
        return 12.0

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        from task_weave.synthesis.explore.goals import LIBREOFFICE_GOAL_ORDER
        return list(LIBREOFFICE_GOAL_ORDER)

    def get_synthesis_prompt(self) -> str:
        return LIBREOFFICE_SYNTHESIS_PROMPT

    def get_cli_registry(self) -> list[dict[str, Any]]:
        from task_weave.synthesis.cli_tools import load_cli_registry
        tools: list[dict[str, Any]] = []
        for tool in load_cli_registry("libreoffice"):
            name = tool.get("name")
            if name not in LIBREOFFICE_WRITER_CLI_TOOL_NAMES:
                continue
            updated = dict(tool)
            updated["usage"] = LIBREOFFICE_WRITER_ALIAS_USAGE.get(name, str(name))
            tools.append(updated)
        return tools

    def get_gui_whitelist(self) -> list[dict[str, Any]]:
        """GUI tools that remain distinct from the LibreOffice CLI registry."""
        return [
            {
                "name": "format_text_selection",
                "match": ["bold", "italic", "underline", "font size", "font color"],
                "description": "Apply formatting to selected text via toolbar or Format menu.",
            },
            {
                "name": "insert_image_or_object",
                "match": ["insert", "image", "picture", "object", "chart"],
                "description": "Insert images, charts, or OLE objects via Insert menu.",
            },
        ]

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **LibreOffice CLI guidance:**\n"
            "  Use only the listed LibreOffice registry aliases in ```cli blocks; the runner expands them to the current open ODT file.\n"
            "  Good CLI uses: `libreoffice_writer_list`, `libreoffice_writer_table_list`, table row/cell/background aliases, append-at-end heading/paragraph/list/page-break edits, `libreoffice_document_save`, and export aliases.\n"
            "  Do not call raw `/home/user/.local/bin/cli-anything-libreoffice ...` commands, `document json`, session/history/undo, sidecar-project inspection, or unlisted subcommands.\n"
            "  For precise existing Writer table edits, prefer `libreoffice_writer_table_list`, `libreoffice_writer_table_insert_row`, `libreoffice_writer_table_set_cell`, and `libreoffice_writer_table_set_row_background` over GUI coordinates.\n"
            "  Do not use CLI for unsupported existing-content paragraph edits, style application, or precise placement after tables or headings.\n"
            "  Do not add reload/reopen/revert recovery steps to LibreOffice tasks."
        )

    def finalize_tool_pool(self, tool_pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
        finalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        for tool in tool_pool:
            name = self.canonicalize_tool_name(str(tool.get("name", "") or ""))
            if (
                not name
                or name in seen
                or name in LIBREOFFICE_DISALLOWED_SYNTHESIS_TOOL_NAMES
                or self._is_non_writer_tool(name, tool)
            ):
                continue
            updated = dict(tool)
            updated["name"] = name
            seen.add(name)
            finalized.append(updated)
        return finalized

    def _is_non_writer_tool(self, name: str, tool: dict[str, Any]) -> bool:
        lower_name = name.lower()
        if str(tool.get("usage") or "").strip() and not lower_name.startswith("libreoffice_"):
            return True
        if lower_name.startswith(("libreoffice_calc_", "libreoffice_impress_")):
            return True
        if any(token in lower_name for token in LIBREOFFICE_NON_WRITER_TOOL_NAME_TOKENS):
            return True
        text = f"{tool.get('description', '')} {tool.get('rationale', '')}".lower()
        return any(token in text for token in LIBREOFFICE_NON_WRITER_TEXT_TOKENS)

    def canonicalize_tool_name(self, name: str) -> str:
        return LIBREOFFICE_TOOL_ALIASES.get(name, name)

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return LIBREOFFICE_TOOL_SEMANTIC_TOKENS

    def get_procedural_tokens(self) -> tuple[str, ...]:
        return (
            "click ",
            "drag ",
            "select ",
            "right-click",
            "double-click",
            "press ctrl",
        )

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        return (
            "cursor_position",
            "selection_active",
            "sidebar_open",
            "dialog_visible",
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
            and result_vm_path.endswith((".odt", ".ods", ".odp"))
            and not expected_export_path
        ):
            errors.append(
                "export tasks should set result_vm_path to the exported file, "
                "not the source ODF document"
            )
        return errors

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        name = Path(paths["launch_vm_path"]).name
        doc_type = _detect_doc_type(seed.local_path)
        component_flag = {
            "writer": "--writer",
            "calc": "--calc",
            "impress": "--impress",
        }.get(doc_type, "")
        cmd = ["libreoffice"]
        if component_flag:
            cmd.append(component_flag)
        cmd.append(paths["launch_vm_path"])
        return {
            "files_to_place": [
                {
                    "resource_path": f"resources/{Path(seed.local_path).name}",
                    "path": paths["source_vm_path"],
                }
            ],
            "app_launch": {
                "command": cmd,
                "window_title": name,
            },
        }

    def get_setup_review_prompt(self) -> str:
        """LibreOffice-specific setup review prompt."""
        return """\
You are a quality reviewer for LibreOffice document automation benchmark tasks.

You are looking at a LibreOffice window that has just been set up with a seed document.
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

Document file path: {seed_file}

Available CLI Tools (formal task interface):
{cli_tools}

{bpy_reference_section}

Check these aspects:
1. DOCUMENT STATE: Is the document open and showing the expected content?
2. OPERATION FEASIBILITY: Can the described operations (text editing, formatting,
   sheet manipulation, slide editing, style changes, export) be performed from the
   current document state?
3. CONTENT ACCURACY: Do the element references in the instruction (headings, sheet
   names, slide titles, cell references) match what's actually in the document?
4. SPECIFICITY: Is the instruction specific enough for an agent to execute unambiguously?
5. VERIFIER LOGIC: Does the verifier check properties consistent with what the instruction asks?
   The verifier should parse the ODF zip and check content.xml for the expected changes.
6. CLI FEASIBILITY: If the task guidance contains CLI tool commands, check whether the
   referenced parameters and paths are correct for this seed.

A screenshot of the current LibreOffice state is provided with each message.
You have up to 8 actions. Available action types:
- shell: Run a shell command. You can inspect the document file directly.
- gui: Perform a GUI action to explore (e.g., scroll, switch sheets/slides)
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
      "aspect": "document_state" | "operation_path" | "content_accuracy" | "specificity" | "verifier_logic" | "cli_feasibility",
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
