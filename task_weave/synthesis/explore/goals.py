"""Detailed exploration goals for file-based Blender exploration."""

from __future__ import annotations

from typing import Any

GOAL_REGISTRY: dict[str, str] = {
    "structure_visibility": (
        "Goal: reveal object structure, selection flow, and visibility/scale issues for an imported asset.\n"
        "Prioritize these UI states and actions:\n"
        "- Outliner hierarchy: expand scene/object groups and reveal child objects\n"
        "- Object selection and naming: identify which object is the main editable mesh\n"
        "- View framing: frame selected, zoom, isolate, or otherwise make tiny assets visible\n"
        "- Transform inspection: reveal location / rotation / scale fields in the Properties or sidebar panels\n"
        "- File-conditioned cleanup actions: detect if imported geometry is too small, off-center, or hidden\n"
        "Target tool families:\n"
        "- rename object\n"
        "- frame selected object\n"
        "- scale tiny imported asset\n"
        "- inspect object hierarchy and mesh parts"
    ),
    "material_appearance": (
        "Goal: reveal material, shading, and appearance-editing affordances for an imported asset.\n"
        "Prioritize these UI states and actions:\n"
        "- after entering Shading or another material-focused workspace, keep one screenshot where the full asset is still framed in the viewport before drilling into shader details\n"
        "- Material Properties tab and material slots\n"
        "- viewport shading modes that make materials/colors easier to inspect\n"
        "- base color editing or other simple visible appearance controls\n"
        "- evidence of multiple materials, missing textures, or simple recolor workflows\n"
        "- any workflow that would support a grounded 'change how this asset looks' task\n"
        "- avoid spending multiple consecutive actions toggling between the same material slots, the same properties tab, or the same small panel region unless a new dialog or panel actually opens\n"
        "Target tool families:\n"
        "- create or assign material\n"
        "- edit base color\n"
        "- switch viewport shading\n"
        "- inspect material slots and appearance state"
    ),
    "organization_export": (
        "Goal: reveal file completion affordances such as organization, duplication, saving, or export.\n"
        "Prioritize these UI states and actions:\n"
        "- duplicate, move, or organize imported objects\n"
        "- context menus or panel actions related to object management\n"
        "- save / save as / export dialogs or menu paths when safely reachable\n"
        "- any workflow that would support a practical completion task on top of an imported asset\n"
        "- object cleanup, collection organization, and lightweight scene finalization\n"
        "Target tool families:\n"
        "- duplicate object\n"
        "- move or organize object\n"
        "- save edited scene\n"
        "- export result file"
    ),
    "modifier_render_animation": (
        "Goal: reveal modifier, render, animation, camera, and lighting affordances for an imported asset.\n"
        "Prioritize these UI states and actions:\n"
        "- Modifier Properties tab: add and configure modifiers (Subdivision Surface, Bevel, Boolean, etc.)\n"
        "- Render Properties tab: render engine selection (Eevee/Cycles), resolution, samples\n"
        "- Output Properties tab: frame range, FPS, output format\n"
        "- Camera creation and positioning: add camera, set focal length, frame the scene\n"
        "- Lighting setup: add lights (Point, Sun, Area, Spot), adjust strength and color\n"
        "- Animation basics: insert keyframes on location/rotation/scale, set frame range\n"
        "- Timeline or Dope Sheet: navigate frames, verify keyframe placement\n"
        "- any workflow that would support a 'prepare this asset for rendering or animation' task\n"
        "Target tool families:\n"
        "- add modifier (subdivision, bevel)\n"
        "- configure render settings\n"
        "- add camera and set focal length\n"
        "- add light source\n"
        "- insert keyframe on object property\n"
        "- set animation frame range"
    ),
}


DEFAULT_GOAL_ORDER = [
    "structure_visibility",
    "material_appearance",
    "organization_export",
    "modifier_render_animation",
]

# ---------------------------------------------------------------------------
# draw.io exploration goals
# ---------------------------------------------------------------------------

DRAWIO_GOAL_REGISTRY: dict[str, str] = {
    "explore_diagram_structure": (
        "Goal: explore the diagram's shapes, connectors, and page layout.\n"
        "Prioritize these UI states and actions:\n"
        "- Identify all shapes on the canvas: labels, types (rectangle, ellipse, etc.), grouping\n"
        "- Map connector topology: which shapes are linked, edge labels, arrow styles\n"
        "- Page structure: number of pages/tabs, page names, relative layout density\n"
        "- Layer usage: check if multiple layers exist and what they contain\n"
        "- Style inventory: dominant fill colors, stroke colors, font sizes\n"
        "Target tool families:\n"
        "- drawio_shape_list\n"
        "- drawio_connect_list\n"
        "- drawio_page_list\n"
        "- drawio_project_info"
    ),
    "test_editing_operations": (
        "Goal: try adding, removing, and styling shapes and connectors.\n"
        "Prioritize these UI states and actions:\n"
        "- Add a new shape to the canvas and verify it appears\n"
        "- Change fill color or stroke color of an existing shape\n"
        "- Edit a shape label or connector label\n"
        "- Add or remove a connector between two shapes\n"
        "- Resize or reposition a shape\n"
        "- Delete a shape and observe the effect on connected edges\n"
        "Target tool families:\n"
        "- drawio_shape_add\n"
        "- drawio_shape_style\n"
        "- drawio_shape_label\n"
        "- drawio_connect_add\n"
        "- drawio_shape_remove\n"
        "- drawio_connect_remove"
    ),
    "discover_export_workflows": (
        "Goal: explore export capabilities to PNG, SVG, and PDF.\n"
        "Prioritize these UI states and actions:\n"
        "- Locate export menu options or CLI export commands\n"
        "- Try exporting the current page to PNG format\n"
        "- Try exporting to SVG format\n"
        "- Try exporting to PDF format\n"
        "- Check export options: page selection, scale, background, border\n"
        "- Verify exported files are created at expected paths\n"
        "Target tool families:\n"
        "- drawio_export_render\n"
        "- drawio_project_save"
    ),
}

DRAWIO_GOAL_ORDER = [
    "explore_diagram_structure",
    "test_editing_operations",
    "discover_export_workflows",
]

# ---------------------------------------------------------------------------
# Zotero exploration goals
# ---------------------------------------------------------------------------

ZOTERO_GOAL_REGISTRY: dict[str, str] = {
    "explore_library_state": (
        "Goal: browse the Zotero library's collections, items, and tags.\n"
        "Prioritize these UI states and actions:\n"
        "- List all collections and their hierarchy\n"
        "- Browse items in the library: titles, authors, types, years\n"
        "- Inspect item metadata: fields, attachments, notes\n"
        "- List all tags in use and their frequency\n"
        "- Check saved searches if any exist\n"
        "- Understand the overall library size and organization\n"
        "Target tool families:\n"
        "- zotero_collection_list\n"
        "- zotero_collection_tree\n"
        "- zotero_item_list\n"
        "- zotero_item_get\n"
        "- zotero_tag_list"
    ),
    "test_organization_operations": (
        "Goal: try creating collections, moving items, and adding tags.\n"
        "Prioritize these UI states and actions:\n"
        "- Create a new collection via right-click on My Library\n"
        "- Create a subcollection inside an existing collection\n"
        "- Drag items from the center pane into a collection\n"
        "- Add tags to items via the right detail pane Tags section\n"
        "- Remove a tag from an item using the minus button\n"
        "- Add a note to an item via the Notes tab\n"
        "- Rename a collection via right-click\n"
        "- Search for items by title or author using the toolbar search\n"
        "Target tool families:\n"
        "- create_collection_via_menu\n"
        "- create_subcollection\n"
        "- drag_items_to_collection\n"
        "- add_tag_to_selected_item\n"
        "- remove_tag_from_item\n"
        "- rename_collection\n"
        "- quick_search_library"
    ),
    "discover_export_workflows": (
        "Goal: explore citation export and bibliography generation.\n"
        "Prioritize these UI states and actions:\n"
        "- Export items via File > Export Library\n"
        "- Right-click items and choose 'Create Bibliography from Items'\n"
        "- Try different export formats: BibTeX, RIS, CSL-JSON\n"
        "- Generate individual citations using Quick Copy (Ctrl+Shift+C)\n"
        "- List available citation styles via Edit > Preferences > Cite\n"
        "- Try exporting a collection vs individual items\n"
        "- Drag an item to a text editor to test Quick Copy\n"
        "Target tool families:\n"
        "- export_library_via_menu\n"
        "- create_bibliography_from_items\n"
        "- quick_copy_citation\n"
        "- zotero_item_export\n"
        "- zotero_style_list"
    ),
    "explore_pdf_and_annotations": (
        "Goal: explore PDF reading and annotation features.\n"
        "Prioritize these UI states and actions:\n"
        "- Double-click a PDF attachment to open it in the built-in reader\n"
        "- Select text in the PDF and apply a highlight (yellow, red, green)\n"
        "- Add a sticky-note annotation at a specific location\n"
        "- Use the annotation toolbar buttons (highlight, note, area select)\n"
        "- Right-click an annotated PDF and choose 'Add Note from Annotations'\n"
        "- Navigate between pages using the sidebar thumbnails\n"
        "- Close the PDF reader tab and return to library view\n"
        "Target tool families:\n"
        "- open_pdf_in_reader\n"
        "- highlight_pdf_text\n"
        "- add_pdf_note_annotation\n"
        "- extract_pdf_annotations"
    ),
    "explore_item_editing_and_metadata": (
        "Goal: explore editing item metadata and managing creators.\n"
        "Prioritize these UI states and actions:\n"
        "- Click a field in the right detail pane to edit it (title, date, abstract)\n"
        "- Change the Item Type dropdown to a different type\n"
        "- Add a new creator (author/editor) using the + button\n"
        "- Edit an existing creator's name\n"
        "- Switch between first/last name mode for creators\n"
        "- Add or edit the abstract field\n"
        "- Check the Related section and try adding a related item\n"
        "Target tool families:\n"
        "- edit_item_field\n"
        "- change_item_type\n"
        "- add_creator_to_item\n"
        "- add_related_item"
    ),
    "explore_right_click_operations": (
        "Goal: discover operations available via right-click context menus.\n"
        "Prioritize these UI states and actions:\n"
        "- Right-click an item to see context menu options\n"
        "- Try 'Duplicate Item' from the context menu\n"
        "- Try 'Move Item to Trash' and then restore from Trash\n"
        "- Right-click a collection to see collection operations\n"
        "- Right-click a tag in the tag selector to see tag operations\n"
        "- Try 'Generate Report from Items' on selected items\n"
        "- Navigate to the Duplicate Items virtual collection\n"
        "- Try merging duplicate items if any exist\n"
        "Target tool families:\n"
        "- duplicate_item\n"
        "- move_item_to_trash\n"
        "- restore_item_from_trash\n"
        "- generate_report_from_items\n"
        "- merge_duplicate_items\n"
        "- rename_tag_in_selector"
    ),
    "explore_search_and_identifier": (
        "Goal: explore search features and adding items by identifier.\n"
        "Prioritize these UI states and actions:\n"
        "- Use the toolbar search box to filter items\n"
        "- Click the search dropdown to access Advanced Search\n"
        "- Create a saved search with multiple conditions\n"
        "- Click the 'Add Item by Identifier' button (magic wand icon)\n"
        "- Try entering a DOI to auto-fetch item metadata\n"
        "- Sort items by clicking column headers (Date, Title, Creator)\n"
        "- Attach a file to an item using the paperclip button\n"
        "Target tool families:\n"
        "- quick_search_library\n"
        "- create_saved_search\n"
        "- add_item_by_identifier\n"
        "- sort_items_by_column\n"
        "- attach_file_to_item"
    ),
}

ZOTERO_GOAL_ORDER = [
    "explore_library_state",
    "test_organization_operations",
    "discover_export_workflows",
    "explore_pdf_and_annotations",
    "explore_item_editing_and_metadata",
    "explore_right_click_operations",
    "explore_search_and_identifier",
]

# ---------------------------------------------------------------------------
# LibreOffice exploration goals
# ---------------------------------------------------------------------------

LIBREOFFICE_GOAL_REGISTRY: dict[str, str] = {
    "explore_document_structure": (
        "Goal: explore the document's content structure and formatting.\n"
        "Prioritize these UI states and actions:\n"
        "- Identify all content elements: paragraphs, headings, lists, tables\n"
        "- For Calc: list all sheets, check cell contents and formulas\n"
        "- For Impress: list all slides, check titles and text frames\n"
        "- Inspect applied styles: paragraph styles, character styles, page styles\n"
        "- Check document metadata: title, author, page count\n"
        "- Understand the overall document organization\n"
        "Target tool families:\n"
        "- libreoffice_writer_list\n"
        "- libreoffice_calc_list_sheets\n"
        "- libreoffice_impress_list_slides\n"
        "- libreoffice_document_info\n"
        "- libreoffice_style_list"
    ),
    "test_editing_operations": (
        "Goal: try adding, removing, and modifying content elements.\n"
        "Prioritize these UI states and actions:\n"
        "- Add a paragraph or heading to a Writer document\n"
        "- Edit existing text content\n"
        "- Add or remove a table in Writer\n"
        "- Set cell values in Calc\n"
        "- Add or remove slides in Impress\n"
        "- Create and apply a custom style\n"
        "Target tool families:\n"
        "- libreoffice_writer_add_paragraph\n"
        "- libreoffice_writer_add_heading\n"
        "- libreoffice_writer_set_text\n"
        "- libreoffice_writer_remove\n"
        "- libreoffice_calc_set_cell\n"
        "- libreoffice_impress_add_slide\n"
        "- libreoffice_style_create\n"
        "- libreoffice_style_apply"
    ),
    "discover_export_workflows": (
        "Goal: explore export capabilities to PDF, HTML, and other formats.\n"
        "Prioritize these UI states and actions:\n"
        "- List available export presets\n"
        "- Try exporting the document to PDF format\n"
        "- Try exporting to HTML format\n"
        "- Try exporting to plain text (for Writer)\n"
        "- Check export options and preset details\n"
        "- Verify exported files are created at expected paths\n"
        "Target tool families:\n"
        "- libreoffice_export_presets\n"
        "- libreoffice_export_preset_info\n"
        "- libreoffice_export_render\n"
        "- libreoffice_document_save"
    ),
}

LIBREOFFICE_GOAL_ORDER = [
    "explore_document_structure",
    "test_editing_operations",
    "discover_export_workflows",
]

# Register all app-specific goals into the main registry so normalize_goal_specs can resolve them
GOAL_REGISTRY.update(DRAWIO_GOAL_REGISTRY)
GOAL_REGISTRY.update(ZOTERO_GOAL_REGISTRY)
GOAL_REGISTRY.update(LIBREOFFICE_GOAL_REGISTRY)


def resolve_goal_text(goal_name: str) -> str:
    if goal_name not in GOAL_REGISTRY:
        raise KeyError(f"Unknown exploration goal: {goal_name}")
    return GOAL_REGISTRY[goal_name]


def normalize_goal_specs(goals: list[str | dict[str, Any]] | None) -> list[dict[str, str]]:
    """Normalize config/CLI goal input into [{'name': ..., 'prompt': ...}, ...]."""
    values = goals or list(DEFAULT_GOAL_ORDER)
    normalized: list[dict[str, str]] = []
    for idx, item in enumerate(values):
        if isinstance(item, str):
            normalized.append({
                "name": item,
                "prompt": resolve_goal_text(item),
            })
            continue

        if not isinstance(item, dict):
            raise TypeError(f"Goal entry #{idx} must be a string or dict, got {type(item).__name__}")

        name = str(item.get("name") or "").strip()
        prompt = str(item.get("prompt") or "").strip()

        if prompt and not name:
            name = f"custom_goal_{idx + 1:02d}"
        if name and not prompt:
            prompt = resolve_goal_text(name)
        if not name or not prompt:
            raise ValueError(f"Goal entry #{idx} must provide a name, a prompt, or both")

        normalized.append({
            "name": name,
            "prompt": prompt,
        })
    return normalized
