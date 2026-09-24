"""Zotero application adapter for file-based synthesis."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.seed_manifest import SeedRecord


# ---------------------------------------------------------------------------
# Seed introspection helpers
# ---------------------------------------------------------------------------


def _parse_bibtex_basic(file_path: str) -> dict[str, Any]:
    """Lightweight BibTeX parser — extract per-entry structured data."""
    import re

    text = Path(file_path).read_text(encoding="utf-8", errors="replace")
    entries = re.findall(r"@(\w+)\s*\{([^,]*),", text)

    # Split text into per-entry blocks for structured extraction
    entry_blocks = re.split(r"(?=@\w+\s*\{)", text)
    entry_blocks = [b for b in entry_blocks if b.strip().startswith("@")]

    items: list[dict[str, str]] = []
    for block in entry_blocks:
        item: dict[str, str] = {}
        # Entry type and key
        m = re.match(r"@(\w+)\s*\{([^,]*),", block)
        if m:
            item["type"] = m.group(1).lower()
            item["key"] = m.group(2).strip()
        # Title
        tm = re.search(r"^\s*title\s*=\s*\{(.+?)\}\s*[,]?\s*$", block, re.IGNORECASE | re.MULTILINE)
        if tm:
            item["title"] = re.sub(r"[{}]", "", tm.group(1)).strip()
        # Authors
        am = re.search(r"^\s*author\s*=\s*\{(.+?)\}\s*[,]?\s*$", block, re.IGNORECASE | re.MULTILINE)
        if am:
            item["authors"] = _shorten_author_list(am.group(1).strip())
        # Year
        ym = re.search(r"year\s*=\s*[{\"]?(\d{4})[}\"]?", block, re.IGNORECASE)
        if ym:
            item["year"] = ym.group(1)
        if item.get("title"):
            items.append(item)

    entry_types: dict[str, int] = {}
    for etype, _ in entries:
        etype_lower = etype.lower()
        entry_types[etype_lower] = entry_types.get(etype_lower, 0) + 1

    years = [it["year"] for it in items if "year" in it]

    return {
        "format": "bibtex",
        "entry_count": len(entries),
        "entry_types": entry_types,
        "items": items[:15],  # structured per-entry data
        "sample_titles": [it["title"] for it in items[:10]],
        "sample_authors": list(dict.fromkeys(it.get("authors", "") for it in items if it.get("authors")))[:8],
        "year_range": (min(years), max(years)) if years else None,
    }


def _shorten_author_list(authors_str: str, max_authors: int = 3) -> str:
    """Shorten 'A and B and C and D' to 'A, B, C et al.' for readability."""
    parts = [a.strip() for a in authors_str.split(" and ")]
    if len(parts) <= max_authors:
        return ", ".join(parts)
    return ", ".join(parts[:max_authors]) + " et al."


def _parse_ris_basic(file_path: str) -> dict[str, Any]:
    """Lightweight RIS parser — extract entry count and types."""
    text = Path(file_path).read_text(encoding="utf-8", errors="replace")
    import re

    type_lines = re.findall(r"^TY\s*-\s*(.+)$", text, re.MULTILINE)
    titles = re.findall(r"^TI\s*-\s*(.+)$", text, re.MULTILINE)
    if not titles:
        titles = re.findall(r"^T1\s*-\s*(.+)$", text, re.MULTILINE)

    entry_types: dict[str, int] = {}
    for t in type_lines:
        t_stripped = t.strip()
        entry_types[t_stripped] = entry_types.get(t_stripped, 0) + 1

    return {
        "format": "ris",
        "entry_count": len(type_lines),
        "entry_types": entry_types,
        "sample_titles": [t.strip() for t in titles[:5]],
    }


# ---------------------------------------------------------------------------
# Tool semantic tokens
# ---------------------------------------------------------------------------

ZOTERO_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    # Collection management
    "zotero_collection_list": ("collection", "list", "library"),
    "zotero_collection_find": ("collection", "find", "search"),
    "zotero_collection_tree": ("collection", "tree", "hierarchy"),
    "zotero_collection_get": ("collection", "get", "read"),
    "zotero_collection_items": ("collection", "items", "list"),
    "zotero_collection_create": ("collection", "create", "new"),
    "zotero_collection_use_selected": ("collection", "select", "gui"),
    # Item management
    "zotero_item_list": ("item", "list", "library"),
    "zotero_item_find": ("item", "find", "search", "query"),
    "zotero_item_get": ("item", "get", "read", "metadata"),
    "zotero_item_children": ("item", "children", "attachments", "notes"),
    "zotero_item_notes": ("item", "notes", "read"),
    "zotero_item_attachments": ("item", "attachments", "files"),
    "zotero_item_file": ("item", "file", "path", "attachment"),
    "zotero_item_export": ("item", "export", "ris", "bibtex", "format"),
    "zotero_item_citation": ("item", "citation", "csl", "cite"),
    "zotero_item_bibliography": ("item", "bibliography", "csl", "reference"),
    "zotero_item_context": ("item", "context", "aggregate", "llm"),
    "zotero_item_add_to_collection": ("item", "collection", "add", "organize"),
    "zotero_item_move_to_collection": ("item", "collection", "move", "organize"),
    # Note management
    "zotero_note_get": ("note", "get", "read"),
    "zotero_note_add": ("note", "add", "create", "annotate"),
    # Search
    "zotero_search_list": ("search", "list", "saved"),
    "zotero_search_get": ("search", "get", "read"),
    "zotero_search_items": ("search", "execute", "find"),
    # Tags
    "zotero_tag_list": ("tag", "list", "all"),
    "zotero_tag_items": ("tag", "items", "filter"),
    # Import
    "zotero_import_file": ("import", "file", "pdf", "add"),
    "zotero_import_json": ("import", "json", "batch"),
    # Style / export format
    "zotero_style_list": ("style", "csl", "list", "citation"),
    # App lifecycle
    "zotero_app_status": ("app", "status", "health"),
    "zotero_app_launch": ("app", "launch", "start"),
    "zotero_app_ping": ("app", "ping", "alive"),
}


# ---------------------------------------------------------------------------
# Synthesis prompt
# ---------------------------------------------------------------------------

ZOTERO_SYNTHESIS_PROMPT = """\
You are generating a single benchmark task for the Zotero reference manager.

You are given:
- seed information about the bibliography file already imported into Zotero
- a tool chain that the task should naturally require
- screenshots from exploring this seed in Zotero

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

## Constraints

1. The seed file is already imported into the library when the task starts — do NOT ask the agent to import it again. The instruction MUST assume the papers are already in "My Library" and ready to be organized, exported, or searched. Never phrase the instruction as if the agent needs to find, download, or import the papers.
2. The instruction must be a natural, goal-oriented request (what a researcher would actually want to do), not a click-by-click tutorial.
2a. The instruction must describe the desired final result, not a click-by-click recipe. Put operational hints in `task_guidance`, not in `instruction`.
3. The task must plausibly require the given tool chain in order.
4. The verifier must check the final state of the Zotero library (via CLI queries or file inspection), not transient GUI state.
5. `result_vm_path` should point to an exported file if the task produces one, or to `/home/user/.zotero/zotero/` if the task modifies library state in-place.
6. Keep setup minimal — the library is already populated.
7. Tasks should be completable in 5-15 agent steps.
8. The verifier must be a Python function with entrypoint `def verify():` that returns a dict with `"success": True/False`. See the verifier template below.
9. Only reference CLI commands that appear in Available CLI Tools above. Do NOT invent commands.
10. The instruction must reference items, authors, tags, or topics that actually exist in the seed data. Each item's authors and year are listed in the seed info — use ONLY those exact values, do not guess or assume.
11. The VM environment uses paths under /home/user/. Use /home/user/Desktop/, /home/user/Documents/, or /tmp/ for output files. Do NOT use any other paths.
12. After import, the library contains ONLY the items from the seed file. There are NO pre-existing collections, NO saved searches, and NO custom tags (only automatic tags from BibTeX keywords like "Computer Science - Machine Learning"). The task must either work with this initial state or explicitly create any needed collections/tags as part of the task.
13. The CLI binary is `cli-anything-zotero`. In verifier_code, call it via `subprocess.run(['cli-anything-zotero', '<subcommand>', ...])`. NEVER use tool names like `zotero_item_list` as binary names — those are logical names, not executables.
14. The instruction must specify ONE clear output path. Do NOT mention multiple conflicting paths. The verifier_code must check the SAME path mentioned in the instruction.
15. The instruction must NOT repeat or rephrase the export path. State it once, clearly. Example: "Export the collection as BibTeX to /home/user/Desktop/output.bib" — do NOT add "Save the file as 'output.bib' in the Desktop folder" afterward.

## Verifier template

The verifier MUST follow this pattern. Use `subprocess.run(['cli-anything-zotero', ...])` for CLI queries, or `open(path)` for file checks:

```python
import os
import subprocess
import json

def verify():
    result = {"success": False, "details": {}}

    # Example: check exported file
    export_path = "/home/user/Desktop/output.bib"
    if not os.path.exists(export_path):
        result["details"]["error"] = "File not found"
        return result

    with open(export_path, "r") as f:
        content = f.read()

    # Check content...
    result["success"] = "expected_string" in content
    return result
```

To query Zotero state from the verifier:
```python
proc = subprocess.run(
    ['cli-anything-zotero', 'item', 'list'],
    capture_output=True, text=True
)
items = json.loads(proc.stdout) if proc.returncode == 0 else []
```

NEVER use `subprocess.run(['zotero_item_list'])` — that binary does not exist.

## Good task categories

- **Organization**: move items between collections, create a new collection and populate it, tag items by topic
- **Export**: export a subset of items in a specific citation format (BibTeX, RIS, CSL-JSON)
- **Annotation**: add notes to items summarizing key findings
- **Search + action**: find items matching criteria, then perform an action on them
- **Citation**: generate a bibliography in a specific style for selected items

## Output format

Return a single JSON object with these fields:
- `instruction`: natural language task description
- `seed_resource`: object with `local_path`, `vm_path`, `format`
- `light_setup_spec`: setup steps (files_to_place, app_launch)
- `task_guidance`: step-by-step hints for the agent using ONLY commands from Available CLI Tools
- `result_vm_path`: path to the final artifact or Zotero data dir
- `verifier_code`: Python code with `def verify():` that checks task completion
- `expected`: expected values for the verifier
- `related_apps`: ["zotero"]
"""


# ---------------------------------------------------------------------------
# Adapter class
# ---------------------------------------------------------------------------

@register_adapter
class ZoteroAdapter(AppAdapter):
    """Adapter for Zotero reference manager (.bib, .ris, .pdf seeds)."""

    name = "zotero"
    supported_formats = ["bib", "ris", "pdf"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{seed.seed_id}.json"

        fmt = seed.format.lower()
        if fmt == "bib":
            meta = _parse_bibtex_basic(seed.local_path)
        elif fmt == "ris":
            meta = _parse_ris_basic(seed.local_path)
        elif fmt == "pdf":
            meta = {"format": "pdf", "entry_count": 1, "entry_types": {"pdf": 1}}
        else:
            meta = {"format": fmt, "entry_count": 0}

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
        # The base image can contain a prior Zotero library.  Each evaluation
        # must begin with only its own seed, otherwise an unrelated task can
        # satisfy searches or hide an import failure behind stale records.
        reset = vm.shell(
            "pkill -x zotero || true; "
            "rm -rf /home/user/Zotero; "
            "mkdir -p /home/user/Zotero /home/user/Documents",
            wait=1.0,
        )
        if not reset.get("ok"):
            raise RuntimeError("Failed to reset the Zotero task library")
        ok = vm.upload_file(seed.local_path, paths["source_vm_path"])
        if not ok:
            raise RuntimeError(f"Failed to upload seed to VM: {seed.local_path}")
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        # Enable Local API BEFORE launching so Zotero reads the config on startup.
        # Then launch Zotero. The two commands are chained with && to ensure order.
        return (
            "export PATH=/home/user/.local/bin:$PATH; cli-anything-zotero app enable-local-api && "
            "DISPLAY=:0 zotero > /tmp/zotero.log 2>&1 &"
        )

    def get_post_launch_commands(self, seed: SeedRecord, vm_paths: dict[str, str]) -> list[str]:
        """Keep the runner's post-launch readiness phase for the GUI import."""
        return [
            "true",
        ]

    def build_kill_cmd(self) -> str:
        return "pkill -f zotero || true"

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        return (
            f"Explore this Zotero library populated from: {seed.seed_id}. "
            f"Seed file: {vm_paths['source_vm_path']}. "
            "Focus on library organization (collections, tags), "
            "item metadata, export capabilities, note-taking, "
            "and search functionality. "
            "Try operations like creating collections, moving items, "
            "adding tags, exporting citations, and adding notes."
        )

    def get_app_description(self) -> str:
        return (
            "Zotero — open-source reference manager for academic research. "
            "Manages bibliographic items (papers, books, etc.) with metadata, "
            "PDFs, notes, and tags. Supports collections (folders), saved searches, "
            "citation export (BibTeX, RIS, CSL-JSON), and bibliography generation. "
            "Main UI: library pane (left), item list (center), detail pane (right). "
            "Also accessible via CLI (cli-anything-zotero) for programmatic operations."
        )

    def get_app_launch_wait(self) -> float:
        # A process can exist well before the first-run profile and Import
        # wizard are interactive on a fresh VM.
        return 60.0

    def get_readiness_command(self) -> str | None:
        # The Local API/connector can lag behind the desktop process on a fresh
        # VM profile. The CLI has a SQLite fallback for the file-based tasks, so
        # use the actual application process as the launch gate.
        return "pgrep -f '/opt/zotero/zotero-bin' >/dev/null && echo available"

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        from task_weave.synthesis.explore.goals import ZOTERO_GOAL_ORDER
        return list(ZOTERO_GOAL_ORDER)

    def get_gui_whitelist(self) -> list[dict[str, Any]]:
        """GUI tools that must survive dedup — covers Zotero's real GUI operations."""
        return [
            # --- PDF Reader & Annotation ---
            {
                "name": "open_pdf_in_reader",
                "match": ["pdf", "reader", "open", "double-click"],
                "description": "Double-click a PDF attachment in the item list to open it in Zotero's built-in PDF reader tab.",
            },
            {
                "name": "highlight_pdf_text",
                "match": ["highlight", "pdf", "annotation", "select"],
                "description": "Select text in the PDF reader and apply a color highlight annotation using the toolbar or right-click menu.",
            },
            {
                "name": "add_pdf_note_annotation",
                "match": ["pdf", "note", "annotation", "sticky"],
                "description": "Click a location in the PDF reader to place a sticky-note annotation with custom text.",
            },
            {
                "name": "extract_pdf_annotations",
                "match": ["extract", "annotation", "note", "pdf"],
                "description": "Right-click an annotated PDF attachment and select 'Add Note from Annotations' to extract all highlights and notes into a child note.",
            },
            # --- Right-click Context Menu Operations ---
            {
                "name": "create_bibliography_from_items",
                "match": ["bibliography", "create", "right-click", "clipboard"],
                "description": "Select one or more items, right-click, and choose 'Create Bibliography from Items' to copy or save a formatted reference list.",
            },
            {
                "name": "generate_report_from_items",
                "match": ["report", "generate", "right-click"],
                "description": "Select items, right-click, and choose 'Generate Report from Items' to produce an HTML report of metadata and notes.",
            },
            {
                "name": "duplicate_item",
                "match": ["duplicate", "item", "right-click", "copy"],
                "description": "Right-click an item and select 'Duplicate Item' to create a copy with identical metadata.",
            },
            {
                "name": "merge_duplicate_items",
                "match": ["merge", "duplicate", "combine"],
                "description": "Select duplicate items in the 'Duplicate Items' virtual collection, then click 'Merge N Items' to combine them into one record.",
            },
            {
                "name": "move_item_to_trash",
                "match": ["trash", "delete", "remove", "right-click"],
                "description": "Right-click an item and select 'Move Item to Trash' to soft-delete it from the library.",
            },
            {
                "name": "restore_item_from_trash",
                "match": ["restore", "trash", "right-click"],
                "description": "Navigate to Trash, right-click an item, and select 'Restore to Library' to recover it.",
            },
            # --- Item Metadata Editing ---
            {
                "name": "edit_item_field",
                "match": ["edit", "field", "metadata", "title", "date", "abstract"],
                "description": "Click a field in the right-side detail pane (title, date, abstract, publisher, etc.) and type a new value to edit item metadata.",
            },
            {
                "name": "change_item_type",
                "match": ["item type", "change", "convert", "dropdown"],
                "description": "Click the 'Item Type' dropdown in the detail pane and select a different type (e.g., Journal Article → Conference Paper) to reclassify the item.",
            },
            {
                "name": "add_creator_to_item",
                "match": ["creator", "author", "add", "editor"],
                "description": "Click the '+' button next to the creators list in the detail pane to add a new author, editor, or other creator role.",
            },
            # --- Tag Operations (GUI) ---
            {
                "name": "add_tag_to_selected_item",
                "match": ["tag", "add", "item", "panel"],
                "description": "Click the Tags section in the right detail pane, click the add field, type a tag name, and press Enter to assign it.",
            },
            {
                "name": "remove_tag_from_item",
                "match": ["tag", "remove", "delete", "minus"],
                "description": "In the Tags section of the detail pane, click the minus icon next to a tag to remove it from the item.",
            },
            {
                "name": "rename_tag_in_selector",
                "match": ["tag", "rename", "selector"],
                "description": "Right-click a tag in the bottom-left tag selector panel and choose 'Rename Tag' to change it across all items.",
            },
            {
                "name": "filter_library_by_tag",
                "match": ["tag", "filter", "selector", "click"],
                "description": "Click a tag in the tag selector panel to filter the item list to only show items with that tag.",
            },
            # --- Collection Operations (GUI) ---
            {
                "name": "create_collection_via_menu",
                "match": ["collection", "create", "new", "right-click"],
                "description": "Right-click 'My Library' in the left pane and select 'New Collection', type a name, and confirm to create a new collection folder.",
            },
            {
                "name": "create_subcollection",
                "match": ["subcollection", "nested", "child", "right-click"],
                "description": "Right-click an existing collection and select 'New Subcollection' to create a nested child collection.",
            },
            {
                "name": "rename_collection",
                "match": ["collection", "rename", "right-click"],
                "description": "Right-click a collection in the left pane and select 'Rename Collection' to change its name.",
            },
            {
                "name": "delete_collection",
                "match": ["collection", "delete", "remove", "right-click"],
                "description": "Right-click a collection and select 'Delete Collection' (items remain in library, only the folder is removed).",
            },
            {
                "name": "drag_items_to_collection",
                "match": ["drag", "move", "collection", "organize"],
                "description": "Select items in the center pane and drag them onto a collection in the left pane to add them to that collection.",
            },
            # --- Search & Advanced Search ---
            {
                "name": "quick_search_library",
                "match": ["search", "quick", "toolbar", "find"],
                "description": "Click the search box in the toolbar and type a query to filter the current view by title, creator, year, or full-text.",
            },
            {
                "name": "create_saved_search",
                "match": ["saved search", "advanced", "create", "conditions"],
                "description": "Open Edit > Advanced Search (or click the search icon dropdown), define conditions (author contains X, date is after Y, tag is Z), and save as a named search.",
            },
            # --- Export (GUI) ---
            {
                "name": "export_library_via_menu",
                "match": ["export", "file menu", "library", "format"],
                "description": "Select items or a collection, open File > Export Library/Collection, choose a format (BibTeX, RIS, CSL JSON, etc.), and save to a file.",
            },
            {
                "name": "quick_copy_citation",
                "match": ["quick copy", "drag", "citation", "clipboard"],
                "description": "Drag an item from the library into a text editor or use Ctrl+Shift+C to copy a formatted citation to the clipboard using the default Quick Copy style.",
            },
            # --- Add by Identifier ---
            {
                "name": "add_item_by_identifier",
                "match": ["identifier", "doi", "isbn", "magic wand", "add"],
                "description": "Click the 'Add Item by Identifier' toolbar button (magic wand icon), paste a DOI/ISBN/PMID/arXiv ID, and press Enter to auto-fetch and add the item.",
            },
            # --- Attachment Management ---
            {
                "name": "attach_file_to_item",
                "match": ["attach", "file", "paperclip", "add"],
                "description": "Right-click an item or use the paperclip toolbar button to attach a stored copy or linked file (PDF, image, etc.) to the item.",
            },
            {
                "name": "rename_attachment_file",
                "match": ["rename", "attachment", "file"],
                "description": "Right-click an attachment and select 'Rename File from Parent Metadata' to auto-rename the file based on item title/author/year.",
            },
            # --- Related Items ---
            {
                "name": "add_related_item",
                "match": ["related", "link", "connection"],
                "description": "In the Related section of the detail pane, click 'Add' and select another item to create a bidirectional relationship link.",
            },
            # --- View & Layout ---
            {
                "name": "toggle_tag_selector_visibility",
                "match": ["tag selector", "toggle", "layout", "view"],
                "description": "Open View > Layout and toggle the Tag Selector checkbox to show or hide the tag filtering panel.",
            },
            {
                "name": "sort_items_by_column",
                "match": ["sort", "column", "header", "click"],
                "description": "Click a column header (Title, Creator, Date, etc.) in the item list to sort items by that field.",
            },
            {
                "name": "toggle_item_pane_sections",
                "match": ["pane", "section", "collapse", "expand"],
                "description": "Click section headers in the right detail pane (Info, Notes, Tags, Related) to collapse or expand them.",
            },
        ]

    def get_synthesis_prompt(self) -> str:
        return ZOTERO_SYNTHESIS_PROMPT

    def get_cli_registry(self) -> list[dict[str, Any]]:
        cli_path = Path(__file__).resolve().parent.parent.parent / "tool_definitions" / "cli-anything-zotero.json"
        if not cli_path.exists():
            return []
        with open(cli_path, encoding="utf-8") as f:
            return json.load(f)

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return ZOTERO_TOOL_SEMANTIC_TOKENS

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **CLI↔GUI sync for Zotero:**\n"
            "  After CLI changes, verify the results are visible in the Zotero GUI\n"
            "  before terminating. If changes are not visible, try refreshing the view."
        )

    def canonicalize_tool_name(self, name: str) -> str:
        return ZOTERO_TOOL_ALIASES.get(name, name)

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

    def get_procedural_tokens(self) -> tuple[str, ...]:
        return (
            "click ",
            "select ",
            "right-click",
            "double-click",
            "drag ",
        )

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        return (
            "selected_item",
            "panel_visible",
            "dialog_open",
        )

    def validate_export_task(self, pkg: dict[str, Any]) -> list[str]:
        errors = []
        instruction = str(pkg.get("instruction", "") or "").lower()
        result_vm_path = str(pkg.get("result_vm_path", "") or "")
        # If task exports, result should point to the export file, not Zotero internals
        if "export" in instruction and "zotero" in result_vm_path.lower() and "/zotero/" in result_vm_path.lower():
            if not any(result_vm_path.endswith(ext) for ext in (".bib", ".ris", ".json", ".csv", ".xml")):
                errors.append(
                    "export tasks should set result_vm_path to the exported output file"
                )
        return errors

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        return {
            "files_to_place": [
                {
                    "resource_path": f"resources/{Path(seed.local_path).name}",
                    "path": paths["source_vm_path"],
                }
            ],
            "app_launch": {
                "command": ["zotero"],
                "window_title": "Zotero",
                "pre_launch": [
                    "cli-anything-zotero app enable-local-api",
                ],
                "post_launch": [
                    f"cli-anything-zotero import file '{paths['source_vm_path']}'"
                ],
            },
        }

    def get_setup_review_prompt(self) -> str:
        """Zotero-specific setup review prompt."""
        return """\
You are a quality reviewer for Zotero reference management benchmark tasks.

You are looking at a Zotero window that has just been set up with a seed bibliography file.
Your job is to verify whether the following task instruction can be accomplished
starting from this exact library state.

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

Seed file path: {seed_file}

Available CLI Tools (formal task interface):
{cli_tools}

{bpy_reference_section}

Check these aspects:
1. TARGET VISIBILITY: Are collections, items, tags, or notes mentioned in the instruction
   actually present in the current Zotero library? Check the library pane, item list, and
   detail pane for the referenced entities.
2. OPERATION FEASIBILITY: Can the described operations (organizing collections, exporting
   citations, adding notes, tagging items, searching) be performed from the current
   library state?
3. NAMING ACCURACY: Do the collection names, item titles, tag names, or citation styles
   in the instruction match what's actually in the library?
4. SPECIFICITY: Is the instruction specific enough for an agent to execute unambiguously?
5. VERIFIER LOGIC: Does the verifier check properties consistent with what the instruction asks?
   The verifier should inspect the Zotero library state via CLI queries or exported files.
6. CLI FEASIBILITY: If the task guidance contains CLI tool commands such as
   `zotero_collection_create ...`, `zotero_item_export ...`, or `zotero_note_add ...`, check
   whether the referenced collection/item names, parameters, and output paths are correct
   for this seed and whether the command matches an available CLI tool usage pattern.

Important guidance-review rule:
- Do NOT rewrite valid Zotero CLI aliases into raw API calls or manual GUI steps.
  Alias CLI commands listed in Available CLI Tools are valid and preferred as
  agent-facing guidance.
- Only suggest revising CLI guidance when the alias itself is wrong for this task
  (wrong tool name, wrong params, wrong target collection/item, unsupported command,
  or missing critical step).

A screenshot of the current Zotero state is provided with each message — you always
see the latest screen. You have up to 8 actions. Available action types:
- shell: Run a shell command. You can use `cli-anything-zotero` commands to inspect
  library contents (collections, items, tags, etc.) — this is more reliable than
  reading the GUI screenshot. You can also run read-only commands like ls, cat, wmctrl -l.
- gui: Perform a GUI action to explore (e.g., expand collections, select items, switch panes)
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


# Alias mapping for tool name normalization
ZOTERO_TOOL_ALIASES: dict[str, str] = {
    # No legacy aliases yet — add here as needed
}
