"""LibreOffice Impress adapter for file-based synthesis."""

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
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "presentation": "urn:oasis:names:tc:opendocument:xmlns:presentation:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "meta": "urn:oasis:names:tc:opendocument:xmlns:meta:1.0",
    "dc": "http://purl.org/dc/elements/1.1/",
}


LIBREOFFICE_IMPRESS_CLI_TOOL_NAMES = {
    # Document lifecycle
    "libreoffice_document_save",
    "libreoffice_document_info",
    "libreoffice_document_profiles",
    # Impress: full coverage now that the CLI is UNO-live
    "libreoffice_impress_list_slides",
    "libreoffice_impress_add_slide",
    "libreoffice_impress_remove_slide",
    "libreoffice_impress_set_content",
    "libreoffice_impress_add_element",
    "libreoffice_impress_move_slide",
    "libreoffice_impress_duplicate_slide",
    "libreoffice_impress_get_slide",
    "libreoffice_impress_remove_element",
    # Style read-only
    "libreoffice_style_list",
    # Export
    "libreoffice_export_presets",
    "libreoffice_export_preset_info",
    "libreoffice_export_render",
    # Session bookkeeping (read-only)
    "libreoffice_session_status",
    "libreoffice_session_history",
}

LIBREOFFICE_IMPRESS_DISALLOWED_TOOL_NAMES = {
    # Project lifecycle: tasks always start with the seed already open
    "libreoffice_document_new",
    "libreoffice_document_open",
    "libreoffice_document_json",
    # Cross-app contamination: writer / calc helpers must not appear in Impress chains
    "libreoffice_writer_add_paragraph",
    "libreoffice_writer_add_heading",
    "libreoffice_writer_add_list",
    "libreoffice_writer_add_table",
    "libreoffice_writer_add_page_break",
    "libreoffice_writer_remove",
    "libreoffice_writer_list",
    "libreoffice_writer_set_text",
    "libreoffice_calc_add_sheet",
    "libreoffice_calc_remove_sheet",
    "libreoffice_calc_rename_sheet",
    "libreoffice_calc_set_cell",
    "libreoffice_calc_get_cell",
    "libreoffice_calc_list_sheets",
    # Style mutations done via GUI in synthesis tasks; CLI list is allowed
    "libreoffice_style_create",
    "libreoffice_style_modify",
    "libreoffice_style_apply",
    "libreoffice_style_remove",
    # Undo/redo: not a benchmark target
    "libreoffice_session_undo",
    "libreoffice_session_redo",
}

# GUI tools surfaced by explore that are too narrow / hidden-state-dependent to chain reliably.
LIBREOFFICE_IMPRESS_DISALLOWED_GUI_TOOL_NAMES = {
    # PDF security dialog flow — narrow, hidden state, unrealistic in benchmark tasks
    "configure_pdf_security_passwords",
    "open_pdf_security_password_dialog",
    "configure_pdf_export_settings",
}

# Semantic synonym groups: many GUI tools fabricated by explore are surface variants of
# the same operation. Map them to a canonical CLI / canonical GUI name so the chain LLM
# stops generating "Step 1: fill_text_placeholder, Step 2: populate_slide_text_frame".
LIBREOFFICE_IMPRESS_TOOL_ALIASES: dict[str, str] = {
    # Place-text-in-existing-placeholder family → impress_set_content
    "fill_slide_text_frame": "libreoffice_impress_set_content",
    "fill_text_placeholder": "libreoffice_impress_set_content",
    "populate_slide_text_frame": "libreoffice_impress_set_content",
    "fill_placeholder_text_frame": "libreoffice_impress_set_content",
    "fill_slide_text_placeholder": "libreoffice_impress_set_content",
    "fill_slide_content": "libreoffice_impress_set_content",
    "replace_placeholder_text": "libreoffice_impress_set_content",
    "activate_text_placeholder_and_type": "libreoffice_impress_set_content",
    "enter_text_edit_mode": "libreoffice_impress_set_content",
    "insert_content_into_slide": "libreoffice_impress_set_content",
    "add_bullet_points_to_slide": "libreoffice_impress_set_content",
    # New-slide family → impress_add_slide
    "add_slide_with_layout": "libreoffice_impress_add_slide",
    "insert_new_slide_with_layout": "libreoffice_impress_add_slide",
    "create_slide_with_title": "libreoffice_impress_add_slide",
    "create_slide_with_layout_and_edit_title": "libreoffice_impress_add_slide",
    # Insert-text-box family → impress_add_element
    "insert_text_box": "libreoffice_impress_add_element",
    # Duplicate/move - keep ONE canonical GUI name
    "duplicate_current_slide": "duplicate_slide",
    "duplicate_slide_with_layout": "duplicate_slide",
    # Export family → export_render
    "export_presentation_to_pdf": "libreoffice_export_render",
    "export_presentation_as": "libreoffice_export_render",
    "export_presentation_format": "libreoffice_export_render",
    "export_presentation_as_format": "libreoffice_export_render",
    "export_presentation_to_format": "libreoffice_export_render",
    "save_presentation_as_format": "libreoffice_export_render",
    "convert_presentation_format": "libreoffice_export_render",
}

LIBREOFFICE_IMPRESS_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "libreoffice_document_save": ("save", "presentation", "file"),
    "libreoffice_document_info": ("metadata", "info", "presentation"),
    "libreoffice_document_profiles": ("profile", "page", "template"),
    "libreoffice_impress_list_slides": ("slide", "list", "pages"),
    "libreoffice_impress_add_slide": ("slide", "add", "new", "page"),
    "libreoffice_impress_remove_slide": ("slide", "remove", "delete"),
    "libreoffice_impress_set_content": ("slide", "title", "content", "edit", "set"),
    "libreoffice_impress_add_element": ("element", "text box", "add", "shape"),
    "libreoffice_impress_move_slide": ("slide", "move", "reorder"),
    "libreoffice_impress_duplicate_slide": ("slide", "duplicate", "copy"),
    "libreoffice_impress_get_slide": ("slide", "get", "inspect", "details"),
    "libreoffice_impress_remove_element": ("element", "remove", "delete"),
    "libreoffice_style_list": ("style", "list", "formats"),
    "libreoffice_export_presets": ("export", "preset", "format", "list"),
    "libreoffice_export_preset_info": ("export", "preset", "info"),
    "libreoffice_export_render": ("export", "render", "pdf", "pptx", "html"),
    "libreoffice_session_status": ("session", "status", "project"),
    "libreoffice_session_history": ("history", "undo", "redo", "log"),
}


LIBREOFFICE_IMPRESS_SYNTHESIS_PROMPT = """\
You are designing a file-based desktop GUI benchmark task for LibreOffice Impress.

You are given:
- a specific seed presentation file that will exist before the task starts
- screenshots from exploring this seed in LibreOffice Impress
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
1. The task must be grounded in this exact presentation file and its slide titles, text content, or visible structure.
2. The instruction must read like a natural user request that describes the desired final presentation, not a click-by-click recipe.
3. Prefer reliable Impress edits: append a new slide at the end, update the title/body of a specific slide, add a text-box element to a specific slide, save, or export.
4. Optimize for reliability. Prefer tasks completable in 6-12 meaningful actions.
4a. Avoid tasks that require redesigning a whole slide deck. Each task should change one or two slides.
5. Do not require pixel-perfect element positioning, animations/transitions, master-slide editing, slideshow timing, or embedded media.
6. The setup must stay light: only place the seed file and launch LibreOffice Impress.
7. The seed presentation will already be open in Impress when the task starts. Do NOT ask the agent to open the file.
8. The evaluator must be Python code with entrypoint `verify(result, expected, **kwargs)`.
9. The verifier must parse the ODP zip with `zipfile` and `xml.etree.ElementTree`, inspect `content.xml`, and check meaningful presentation properties such as the number of `draw:page` elements, slide titles (concatenated text under `draw:frame[presentation:class='title']`), text-frame contents, or new draw shapes.
10. The unchanged original seed file should score 0.0 or near 0.0.
11. Use the `result` argument as the path to inspect. Return 0.0 if the file is missing or malformed.
12. Result path policy:
    - Set `result_vm_path` to the edited `.odp` when the task asks to save the presentation.
    - Set `result_vm_path` to the exported artifact only when export is the main deliverable.
    - Use `expected.export_vm_path` only when the task explicitly asks for both the saved presentation and a separate export (e.g., PDF or PPTX).
13. LibreOffice CLI policy:
    - Full commands use `/home/user/.local/bin/cli-anything-libreoffice --json --project "<current .odp path>" ...`.
    - Allowed CLI helpers are `impress list-slides`, `impress add-slide` (append-only), `impress set-content <index>`, `impress add-element <slide_index>`, `document save`, and `export render`.
    - `impress add-slide` is treated as append-only. Do not include `--position`, do not ask for an exact slide-tab placement, and do not make success depend on a guessed slide index for new slides.
    - When a slide index is required for `set-content` or `add-element`, use an index that follows directly from the seed metadata (e.g., the last slide is `slide_count - 1`) or a fresh `impress list-slides` output. Indexes are 0-based.
    - Do not use CLI for removing slides, reordering, undo/history, reopening/reverting, slide masters, or styles.
    - Do not mention or search for `.lo-cli.json` files.
14. `task_guidance` should be short and useful. It may name likely slide anchors (slide title or index) and one fallback, but it must not contradict the instruction.

Return ONLY one JSON block in this shape:
```json
{
  "instruction": "natural language task that starts from an already-open presentation",
  "why_this_task_fits_this_seed": "one concise sentence",
  "seed_id": "seed identifier",
  "seed_resource": {
    "local_path": "resources/presentation.odp",
    "vm_path": "/home/user/Documents/presentation.odp",
    "format": "odp"
  },
  "light_setup_spec": {
    "files_to_place": [
      {
        "resource_path": "resources/presentation.odp",
        "path": "/home/user/Documents/presentation.odp"
      }
    ],
    "app_launch": {
      "command": ["libreoffice", "--impress", "/home/user/Documents/presentation.odp"],
      "window_title": "presentation.odp"
    }
  },
  "evaluator": {
    "kind": "python_verifier",
    "entrypoint": "verify"
  },
  "verifier_code": "import os\\nimport zipfile\\nimport xml.etree.ElementTree as ET\\n\\ndef verify(result, expected, **kwargs) -> float:\\n    if not result or not os.path.exists(result):\\n        return 0.0\\n    return 0.0",
  "task_guidance": "optional short guidance",
  "result_vm_path": "/home/user/Documents/presentation.odp",
  "expected": {
    "type": "rule",
    "rules": {}
  },
  "snapshot": "desktop",
  "source": "file_based_synthesis",
  "related_apps": ["libreoffice_impress"]
}
```
"""


def _frame_text(frame: ET.Element) -> str:
    return " ".join("".join(frame.itertext()).split())


def _parse_impress_metadata(file_path: str) -> dict[str, Any]:
    path = Path(file_path)
    result: dict[str, Any] = {
        "introspection_source": "odp_zip",
        "doc_type": "impress",
        "format": path.suffix.lower().lstrip("."),
        "file_size": path.stat().st_size,
    }
    if path.suffix.lower() != ".odp":
        return result

    try:
        with zipfile.ZipFile(path, "r") as zf:
            result["zip_entries"] = len(zf.namelist())
            root = ET.fromstring(zf.read("content.xml"))
            slides_info: list[dict[str, Any]] = []
            anchors: list[str] = []

            for slide_index, page in enumerate(root.findall(".//draw:page", _NS)):
                page_name = page.get(f"{{{_NS['draw']}}}name", f"page{slide_index + 1}")
                frames = page.findall(".//draw:frame", _NS)
                title_text = ""
                outline_text: list[str] = []
                other_texts: list[str] = []

                for frame in frames:
                    p_class = frame.get(f"{{{_NS['presentation']}}}class", "")
                    text = _frame_text(frame)
                    if not text:
                        continue
                    if p_class in ("title", "subtitle"):
                        if not title_text:
                            title_text = text
                    elif p_class == "outline":
                        outline_text.append(text)
                    else:
                        other_texts.append(text)

                slide_info = {
                    "index": slide_index,
                    "page_name": page_name,
                    "frame_count": len(frames),
                    "title": title_text,
                }
                if outline_text:
                    slide_info["outline"] = outline_text[:6]
                if other_texts:
                    slide_info["other_texts"] = other_texts[:6]
                slides_info.append(slide_info)

                anchor_label = title_text or page_name
                anchors.append(f"slide {slide_index}: {anchor_label}")

            result["slide_count"] = len(slides_info)
            result["slides"] = slides_info[:50]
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
class LibreOfficeImpressAdapter(AppAdapter):
    """Adapter for LibreOffice Impress presentations."""

    name = "libreoffice_impress"
    supported_formats = ["odp", "pptx", "ppt"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{seed.seed_id}.json"
        meta = _parse_impress_metadata(seed.local_path)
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
            "DISPLAY=:0 libreoffice --impress "
            "'--accept=socket,host=localhost,port=2002;urp;StarOffice.ServiceManager' "
            f"--norestore '{vm_paths['launch_vm_path']}' > /tmp/libreoffice_impress.log 2>&1 &"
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
            f"Explore this LibreOffice Impress presentation: {seed.seed_id}. "
            f"File: {vm_paths['launch_vm_path']}. Focus on slide titles, text frames, "
            "outline content, the slide panel/sorter, the Insert menu (text box, image), "
            "saving, and exporting to PDF/PPTX."
        )

    def get_app_description(self) -> str:
        return (
            "LibreOffice Impress is a presentation application for slide decks with titles, "
            "outlines, text frames, and shape elements, supporting save and export to formats "
            "such as PDF, PPTX, and HTML. ODF presentations are .odp ZIP archives containing "
            "content.xml with `draw:page` slides and `draw:frame` text frames."
        )

    def get_app_launch_wait(self) -> float:
        return 12.0

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        return [
            {
                "name": "impress_slide_structure",
                "prompt": (
                    "Goal: explore the deck structure and slide-level anchors.\n"
                    "Prioritize these UI states and actions:\n"
                    "- Identify all slides and their order in the slide panel\n"
                    "- Read each slide's title and main outline content\n"
                    "- Locate natural targets for editing: title text, body bullets, last slide\n"
                    "- Use CLI only for slide listing and document info\n"
                    "Target tool families:\n"
                    "- libreoffice_impress_list_slides\n"
                    "- libreoffice_document_info"
                ),
            },
            {
                "name": "impress_editing_operations",
                "prompt": (
                    "Goal: try reliable Impress editing workflows on the open presentation.\n"
                    "Prioritize these UI states and actions:\n"
                    "- Append a new slide at the end with a clear title and content\n"
                    "- Update the title or body of a specific existing slide\n"
                    "- Add a small text-box element to an existing slide\n"
                    "- Do not delete, reorder, or restyle slides\n"
                    "Target tool families:\n"
                    "- libreoffice_impress_add_slide\n"
                    "- libreoffice_impress_set_content\n"
                    "- libreoffice_impress_add_element\n"
                    "- format_text_selection"
                ),
            },
            {
                "name": "impress_save_export",
                "prompt": (
                    "Goal: explore Impress save and export workflows.\n"
                    "Prioritize these UI states and actions:\n"
                    "- Save the edited ODP presentation\n"
                    "- Export to PDF or PPTX only when the task explicitly asks for an exported artifact\n"
                    "- Verify exported files are created at expected paths\n"
                    "Target tool families:\n"
                    "- libreoffice_document_save\n"
                    "- libreoffice_export_presets\n"
                    "- libreoffice_export_render"
                ),
            },
        ]

    def get_synthesis_prompt(self) -> str:
        return LIBREOFFICE_IMPRESS_SYNTHESIS_PROMPT

    def get_cli_registry(self) -> list[dict[str, Any]]:
        from task_weave.synthesis.cli_tools import load_cli_registry

        return [
            tool for tool in load_cli_registry("libreoffice_impress")
            if tool.get("name") in LIBREOFFICE_IMPRESS_CLI_TOOL_NAMES
        ]

    def get_gui_whitelist(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "format_text_selection",
                "match": ["bold", "italic", "underline", "font size", "font color"],
                "description": "Apply formatting to selected slide text via the toolbar or Format menu.",
            },
            {
                "name": "insert_image_or_object",
                "match": ["insert", "image", "picture", "object", "chart"],
                "description": "Insert an image, chart, or OLE object into a slide via the Insert menu.",
            },
        ]

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **LibreOffice Impress CLI guidance:**\n"
            "  The seed presentation is already open in the GUI, and the same ODP path is the CLI project path.\n"
            "  Do not use File > Open or a file picker for the seed; if the window is hidden, refocus the existing Impress window.\n"
            "  Use `/home/user/.local/bin/cli-anything-libreoffice --json --project \"<current .odp path>\" ...` "
            "for direct ODP-backed Impress operations.\n"
            "  Good CLI helpers are `impress list-slides`, append-only `impress add-slide`, `impress set-content <index>`, "
            "`impress add-element <slide_index>`, `document save`, and `export render`.\n"
            "  Do not pass `--position` to `impress add-slide`; it appends a slide at the end.\n"
            "  Slide indexes are 0-based and follow the slide-panel order; if unsure, run `impress list-slides` first.\n"
            "  Do not use CLI to delete or reorder slides, undo/history, reopen, reload, revert, or look for sidecar files."
        )

    def finalize_tool_pool(self, tool_pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
        finalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        for tool in tool_pool:
            raw_name = str(tool.get("name", "") or "")
            name = self.canonicalize_tool_name(raw_name)
            if not name:
                continue
            if name in LIBREOFFICE_IMPRESS_DISALLOWED_TOOL_NAMES:
                continue
            if name in LIBREOFFICE_IMPRESS_DISALLOWED_GUI_TOOL_NAMES:
                continue
            if name in seen:
                # Track that another surface form mapped here, so chain selection
                # treats it as one tool instead of generating duplicates
                continue
            updated = dict(tool)
            updated["name"] = name
            if raw_name != name:
                merged = list(updated.get("merged_from", []) or [])
                if raw_name not in merged:
                    merged.append(raw_name)
                updated["merged_from"] = merged
            seen.add(name)
            finalized.append(updated)
        return finalized

    def canonicalize_tool_name(self, name: str) -> str:
        return LIBREOFFICE_IMPRESS_TOOL_ALIASES.get(name, name)

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return LIBREOFFICE_IMPRESS_TOOL_SEMANTIC_TOKENS

    def get_procedural_tokens(self) -> tuple[str, ...]:
        return ("click ", "drag ", "select ", "right-click", "double-click", "press ctrl")

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        return ("cursor_position", "selection_active", "dialog_visible", "active_slide")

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
            and result_vm_path.endswith(".odp")
            and not expected_export_path
        ):
            errors.append("export tasks should set result_vm_path to the exported file, not the source ODP presentation")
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
                "command": ["libreoffice", "--impress", paths["launch_vm_path"]],
                "window_title": name,
            },
        }

    def get_setup_review_prompt(self) -> str:
        return """\
You are a quality reviewer for LibreOffice Impress presentation automation benchmark tasks.

You are looking at a LibreOffice Impress window that has just been set up with a seed presentation.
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

Presentation file path: {seed_file}

Available CLI Tools:
{cli_tools}

{bpy_reference_section}

Check these aspects:
1. PRESENTATION STATE: Is the expected presentation open in Impress and showing the first slide?
2. OPERATION FEASIBILITY: Are the requested slide append, title/body edits, text-box additions, save, or export operations feasible?
3. CONTENT ACCURACY: Do referenced slide titles, indexes, and outline text match the presentation?
4. SPECIFICITY: Is the instruction unambiguous without requiring guessed slide indexes for placement of newly added slides?
5. VERIFIER LOGIC: Does the verifier parse content.xml and check properties (slide count, titles, frame text, new shapes) matching the instruction?
6. CLI FEASIBILITY: If CLI commands are mentioned, do they use the current .odp path and supported Impress commands (no remove/reorder, no `--position` for add-slide)?

A screenshot of the current Impress state is provided with each message.
Use shell for read-only inspection, gui for exploration, and decide for the final JSON verdict.
"""
