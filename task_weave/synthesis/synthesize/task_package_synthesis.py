"""Task package synthesis for file-based tasks (multi-app via adapters)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from loguru import logger
from rich.console import Console
from rich.panel import Panel

from task_weave.synthesis.pipeline import SynthStep
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.cli_tools import format_tools_short
from task_weave.synthesis.explore.introspection import build_light_setup_spec, build_seed_resource_spec, default_vm_seed_paths
from task_weave.synthesis.seed_manifest import SeedRecord
from task_weave.synthesis.synthesize.validation import validate_task_package


# Default prompt — used when no adapter provides one (backward compat)
from task_weave.synthesis.adapters.blender import BLENDER_SYNTHESIS_PROMPT
PROMPT = BLENDER_SYNTHESIS_PROMPT

_COMMON_CONSISTENCY_REQUIREMENTS = """

Cross-field consistency requirements:
- `instruction`, `task_guidance`, `result_vm_path`, and `verifier_code` must describe the same final artifact.
- If the task exports or saves a new file, the instruction must clearly name that output filename, and the verifier must inspect that same path.
- If `result_vm_path` points to an exported file, treat that exported file as the final deliverable. All result-changing edits must happen before the export, and the export should be the final result-producing action.
- Do not add post-export goals that do not change the exported/saved result file. Every required outcome in the instruction must be reflected in the final artifact at `result_vm_path`.
- If the verifier needs to inspect editable document structure or metadata that is not preserved in an exported artifact, set `result_vm_path` to the saved editable document file instead of the export. If the task also requires an exported artifact, put that path in `expected.export_vm_path` and inspect it via `expected`; do not hardcode a second companion document path inside `verifier_code`.
- If the task does not create a new file, prefer verifying the already-open working file instead of inventing a different result path.
- If you choose a different saved-file path than the file initially opened at task start, the instruction or guidance must explicitly tell the agent to create that exact file.
- Any CLI command written into `task_guidance` must exactly match an available CLI tool usage and parameter naming scheme. Do not invent unsupported flags or pseudo-commands.
- Format every CLI command in `task_guidance` as an exact inline code snippet wrapped in backticks, for example `` `tool_name --param value` ``. Do not leave CLI commands as plain text.
- Use CLI guidance only for tools that are explicitly listed in Available CLI Tools. Do not invent a new CLI alias just because an operation might be possible through an app's internal API.
- Do not put abstract exploration/tool-chain names such as `insert_table_column`, `apply_heading_style`, or `update_document_metadata` in agent-facing guidance unless that exact name is listed in Available CLI Tools. Rewrite those as ordinary GUI menu steps.
- If a required operation has no matching CLI tool in Available CLI Tools, keep that part of the guidance as a GUI step instead of rewriting it as CLI.
- The verifier must check the semantic result requested by the instruction, not only file existence.
- When verifying an exported/saved result file, check only properties that can still be observed from that final artifact. Do not require internal editor-only state that may not survive export/save, such as transient selection, active workspace, or app-specific edit history.
"""


def _format_tool_chain(tool_chain: list[dict]) -> str:
    if not tool_chain:
        return "  (none)"
    lines = []
    for idx, tool in enumerate(tool_chain):
        name = tool.get('name', '?')
        desc = tool.get('description', '')
        lines.append(f"  {idx + 1}. {name} — {desc}")
    return "\n".join(lines)


def _json_for_prompt(value: object, *, max_chars: int = 12000) -> str:
    rendered = json.dumps(value, ensure_ascii=False, indent=2, default=str)
    if len(rendered) <= max_chars:
        return rendered
    return rendered[:max_chars] + "\n... [truncated]"


def _format_seed_bound_context(
    *,
    seed: SeedRecord,
    adapter: AppAdapter | None,
    tool_chain: list[dict],
    app_description: str,
    exploration_reasoning: str,
    semantic_summary: dict,
    support_runs: list[dict],
    cli_tools_text: str,
) -> str:
    """Render current-seed context even when an adapter prompt omits placeholders.

    Some adapter prompts are intentionally short and do not contain placeholders
    like SEED_INFO or TOOL_CHAIN. The synthesis model still needs the exact seed
    file and VM launch paths; otherwise it can reuse concepts from neighboring
    seeds in the same app batch.
    """
    vm_paths = default_vm_seed_paths(seed, adapter=adapter)
    seed_resource = build_seed_resource_spec(seed, adapter=adapter)
    light_setup = build_light_setup_spec(seed, adapter=adapter)
    app_name = adapter.name if adapter else "blender"
    return f"""

Current seed binding (authoritative; do not infer a different seed):
- app: {app_name}
- seed_id: {seed.seed_id}
- host_seed_filename: {Path(seed.local_path).name}
- host_seed_path: {seed.local_path}
- vm_source_path: {vm_paths.get("source_vm_path", "")}
- vm_launch_path: {vm_paths.get("launch_vm_path", "")}
- vm_project_path: {vm_paths.get("project_vm_path", vm_paths.get("launch_vm_path", ""))}
- vm_project_dir: {vm_paths.get("project_dir_vm_path", vm_paths.get("project_vm_path", vm_paths.get("launch_vm_path", "")))}

The rollout setup will open exactly this seed using this setup contract:
{_json_for_prompt(light_setup, max_chars=8000)}

The generated task MUST be about the opened seed above. Do not mention a
different project, seed, layer set, scene, script, layout, or output workflow
unless it is present in the seed metadata below or in the screenshots for this
same seed. In particular, names from other seeds in the same application batch
are invalid for this task.

Seed resource contract to put in the task package:
{_json_for_prompt(seed_resource, max_chars=4000)}

Seed manifest/introspection metadata:
{seed.to_prompt_block()}

Seed semantic summary:
{_json_for_prompt(semantic_summary, max_chars=10000) if semantic_summary else "(none)"}

Application description:
{app_description}

Required tool chain for this task:
{_format_tool_chain(tool_chain)}

Available CLI tools:
{cli_tools_text or "(none)"}

Exploration reasoning for this exact seed:
{exploration_reasoning or "(none)"}

Support runs for this exact seed:
{_json_for_prompt(support_runs, max_chars=8000) if support_runs else "(none)"}
"""


def _parse_json_block(raw: str) -> dict:
    blocks = re.findall(r"```(?:json)?\s*(.*?)\s*```", raw, re.DOTALL)
    text = blocks[0] if blocks else raw.strip()
    return json.loads(text)


def _tool_names(tool_chain: list[dict] | None) -> list[str]:
    return [str(tool.get("name", "") or "") for tool in (tool_chain or []) if isinstance(tool, dict)]


def _tool_semantic_tokens(name: str, adapter: AppAdapter | None = None) -> tuple[str, ...]:
    """Get semantic tokens for a tool name. Checks adapter first, then falls back to Blender tokens."""
    if adapter is not None:
        tokens = adapter.get_tool_semantic_tokens()
        if name in tokens:
            return tokens[name]
    # Fallback to blender tokens for backward compat
    from task_weave.synthesis.adapters.blender import BLENDER_TOOL_SEMANTIC_TOKENS
    return BLENDER_TOOL_SEMANTIC_TOKENS.get(name, ())


def _is_substantive_tool(name: str, adapter: AppAdapter | None = None) -> bool:
    return bool(_tool_semantic_tokens(name, adapter))


def _covers_tool_semantics(text: str, tool_name: str, adapter: AppAdapter | None = None) -> bool:
    lowered = (text or "").lower()
    tokens = _tool_semantic_tokens(tool_name, adapter)
    if not tokens:
        return True
    return any(token in lowered for token in tokens)


def _validate_tool_chain_coverage(pkg: dict, tool_chain: list[dict] | None, adapter: AppAdapter | None = None) -> list[str]:
    names = _tool_names(tool_chain)
    if not names:
        return []

    guidance_text = str(pkg.get("task_guidance", "") or "")
    instruction_text = str(pkg.get("instruction", "") or "").lower()
    combined_text = " ".join(
        str(pkg.get(key, "") or "")
        for key in ("instruction", "task_guidance", "why_this_task_fits_this_seed", "verifier_code")
    ).lower()
    verifier_text = str(pkg.get("verifier_code", "") or "").lower()
    errors: list[str] = []

    missing_task_coverage = [
        name
        for name in names
        if _is_substantive_tool(name, adapter) and not _covers_tool_semantics(combined_text, name, adapter)
    ]
    if missing_task_coverage:
        errors.append(
            "task package does not clearly cover substantive tool(s): "
            + ", ".join(missing_task_coverage)
        )

    instruction_required = [name for name in names if _is_substantive_tool(name, adapter)]
    missing_instruction_coverage = [
        name for name in instruction_required
        if not _covers_tool_semantics(instruction_text, name, adapter)
    ]
    if missing_instruction_coverage:
        errors.append(
            "instruction does not clearly mention substantive tool effect(s): "
            + ", ".join(missing_instruction_coverage)
        )

    export_tools = [name for name in names if "export" in name]
    non_export_substantive = [name for name in names if _is_substantive_tool(name, adapter) and "export" not in name]
    if export_tools and non_export_substantive:
        missing_verifier = [
            name for name in non_export_substantive
            if not _covers_tool_semantics(verifier_text, name, adapter)
        ]
        if missing_verifier:
            errors.append(
                "verifier_code does not check semantic effect(s) of substantive tool(s): "
                + ", ".join(missing_verifier)
            )

    if adapter and adapter.name.startswith("libreoffice"):
        libreoffice_cli_fragments = {
            "libreoffice_document_save": ("libreoffice_document_save", "document save"),
            "libreoffice_document_info": ("libreoffice_document_info", "document info"),
            "libreoffice_writer_add_paragraph": ("libreoffice_writer_add_paragraph", "writer add-paragraph"),
            "libreoffice_writer_add_heading": ("libreoffice_writer_add_heading", "writer add-heading"),
            "libreoffice_writer_add_list": ("libreoffice_writer_add_list", "writer add-list"),
            "libreoffice_writer_add_page_break": ("libreoffice_writer_add_page_break", "writer add-page-break"),
            "libreoffice_writer_list": ("libreoffice_writer_list", "writer list"),
            "libreoffice_style_list": ("libreoffice_style_list", "style list"),
            "libreoffice_export_presets": ("libreoffice_export_presets", "export presets"),
            "libreoffice_export_preset_info": ("libreoffice_export_preset_info", "export preset-info"),
            "libreoffice_export_render": ("libreoffice_export_render", "export render"),
        }
        cli_tool_names = [
            str(tool.get("name", "") or "")
            for tool in (tool_chain or [])
            if (
                str(tool.get("mode", "") or "").lower() == "cli"
                or str(tool.get("name", "") or "").startswith("libreoffice_")
            )
        ]
        missing_cli_guidance = [
            name for name in cli_tool_names
            if name
            and not any(
                fragment in guidance_text
                for fragment in libreoffice_cli_fragments.get(name, (name,))
            )
        ]
        if missing_cli_guidance:
            errors.append(
                "LibreOffice tool-chain CLI tool(s) missing from task_guidance as explicit commands: "
                + ", ".join(missing_cli_guidance)
            )
        if cli_tool_names and re.search(
            r"\b(CLI alternative|If CLI is preferred|if the .* CLI fails|or use CLI|or run `libreoffice_)",
            guidance_text,
            flags=re.IGNORECASE,
        ):
            errors.append(
                "LibreOffice task_guidance makes tool-chain CLI optional/fallback instead of CLI-primary"
            )
        if re.search(r"--items\s+[^`]*[|;]\s*[^`]*", guidance_text, flags=re.IGNORECASE):
            errors.append(
                "LibreOffice writer add-list guidance must use repeated --items arguments, not a pipe/semicolon-joined list"
            )
    return errors


def _is_export_task(pkg: dict, tool_chain: list[dict] | None) -> bool:
    instruction = str(pkg.get("instruction", "") or "").lower()
    if "export" in instruction:
        return True
    return any("export" in name for name in _tool_names(tool_chain))


def _drawio_needs_editable_result(pkg: dict, tool_chain: list[dict] | None, adapter: AppAdapter | None = None) -> bool:
    """Return True when a draw.io task needs XML-level semantic verification."""
    if not (adapter and adapter.name == "drawio"):
        return False
    helper_names = {
        "drawio_project_open",
        "drawio_project_save",
        "drawio_project_info",
        "drawio_project_xml",
        "drawio_shape_list",
        "drawio_connect_list",
        "drawio_page_list",
        "drawio_session_undo",
        "drawio_session_redo",
        "drawio_session_status",
    }
    for name in _tool_names(tool_chain):
        lowered = name.lower()
        if "export" in lowered or lowered in helper_names:
            continue
        return True
    text = " ".join(
        str(pkg.get(key, "") or "")
        for key in ("instruction", "task_guidance", "why_this_task_fits_this_seed")
    ).lower()
    edit_markers = (
        "add ",
        "remove",
        "delete",
        "style",
        "fill",
        "stroke",
        "font",
        "label",
        "rename",
        "connect",
        "connector",
        "duplicate",
        "page",
        "layer",
        "layout",
        "shape",
        "node",
    )
    return any(marker in text for marker in edit_markers)


def _default_export_extension(tool_chain: list[dict] | None, adapter: AppAdapter | None = None) -> str:
    names = set(_tool_names(tool_chain))
    if adapter is not None:
        adapter_ext = adapter.get_default_export_extension(tool_chain)
        if adapter_ext:
            return adapter_ext
    if adapter and adapter.name == "drawio":
        if "drawio_project_xml" in names:
            return ".xml"
        if "export_diagram_to_format" in names:
            return ".svg"
        if "drawio_export_render" in names or any("export" in name for name in names):
            return ".png"
        return ".drawio"
    if adapter and adapter.name == "zotero":
        if any("export" in name and "bibtex" in str(tool_chain) for name in names):
            return ".bib"
        if any("export" in name and "ris" in str(tool_chain) for name in names):
            return ".ris"
        if any("export" in name for name in names):
            return ".bib"
        if any("bibliography" in name or "citation" in name for name in names):
            return ".txt"
        # Zotero tasks that modify library state don't produce export files
        return ""
    if "export_scene_to_obj" in names:
        return ".obj"
    if "export_scene_to_gltf" in names or "configure_gltf_export_options" in names:
        return ".glb"
    if "drawio_export_render" in names:
        return ".png"
    return ".bin"


def _extract_document_paths(text: str) -> list[str]:
    if not text:
        return []
    return re.findall(r"/home/user/Documents/[A-Za-z0-9._/\\-]+", text)


def _extract_export_filename(text: str, default_ext: str) -> str | None:
    if not text:
        return None
    pattern = (
        r"([A-Za-z0-9._-]+\."
        r"(?:glb|gltf|obj|drawio|xml|png|svg|pdf|jpg|jpeg|geojson|gpkg|shp|csv|json|tif|tiff))"
    )
    matches = re.findall(pattern, text, re.IGNORECASE)
    if matches:
        return matches[0]
    quoted = re.findall(r"'([A-Za-z0-9._-]+)'", text)
    for item in quoted:
        if "." in item:
            return item
    if "export" in text.lower():
        return None
    return None


def _has_allowed_suffix(path: str, suffixes: tuple[str, ...] | None) -> bool:
    if not suffixes:
        return True
    return path.lower().endswith(tuple(s.lower() for s in suffixes))


def _looks_generic_object_name(name: str) -> bool:
    text = (name or "").strip()
    if not text:
        return True
    patterns = [
        r"^Object(?:\.\d+|_\d+)?$",
        r"^Mesh(?:\.\d+|_\d+)?$",
        r"^Cube(?:\.\d+|_\d+)?$",
        r"^Plane(?:\.\d+|_\d+)?$",
        r"^Camera(?:\.\d+|_\d+)?$",
        r"^Light(?:\.\d+|_\d+)?$",
        r"^alpha\.",
    ]
    return any(re.match(pattern, text, re.IGNORECASE) for pattern in patterns)


def _infer_export_result_vm_path(
    pkg: dict,
    seed: SeedRecord,
    tool_chain: list[dict] | None,
    adapter: AppAdapter | None = None,
) -> str:
    vm_paths = default_vm_seed_paths(seed, adapter=adapter)
    text_candidates = [
        str(pkg.get("result_vm_path", "") or ""),
        str(pkg.get("instruction", "") or ""),
        str(pkg.get("task_guidance", "") or ""),
        str(pkg.get("verifier_code", "") or ""),
    ]
    doc_paths: list[str] = []
    for text in text_candidates:
        doc_paths.extend(_extract_document_paths(text))
    allowed_suffixes: tuple[str, ...] | None = None
    if adapter and adapter.name == "drawio":
        # draw.io export tasks should verify the exported artifact, not the
        # editable source diagram or a stale Blender result path.
        allowed_suffixes = (".xml", ".png", ".svg", ".pdf", ".jpg", ".jpeg")
    elif adapter:
        allowed_suffixes = adapter.get_allowed_export_suffixes()
    for path in doc_paths:
        lowered = path.lower()
        if lowered.endswith(".blend"):
            continue
        if not _has_allowed_suffix(path, allowed_suffixes):
            continue
        if not path.endswith(".blend"):
            return path

    default_ext = _default_export_extension(tool_chain, adapter=adapter)
    for text in text_candidates:
        filename = _extract_export_filename(text, default_ext)
        if (
            filename
            and not filename.lower().endswith(".blend")
            and _has_allowed_suffix(filename, allowed_suffixes)
        ):
            return f"/home/user/Documents/{Path(filename).name}"

    seed_slug = re.sub(r"[^a-z0-9]+", "_", seed.seed_id.lower()).strip("_") or "exported_asset"
    return f"/home/user/Documents/{seed_slug}_exported{default_ext}"


def _text_mentions_path(pkg: dict, path: str) -> bool:
    if not path:
        return False
    path_lower = path.lower()
    filename_lower = Path(path).name.lower()
    text = " ".join(
        str(pkg.get(key, "") or "")
        for key in ("instruction", "task_guidance", "why_this_task_fits_this_seed", "verifier_code")
    ).lower()
    return path_lower in text or bool(filename_lower and filename_lower in text)


def _stable_visible_target(seed: SeedRecord) -> str:
    object_names = seed.metadata.get("object_names")
    if isinstance(object_names, list):
        for item in object_names:
            text = str(item or "").strip()
            if text and not _looks_generic_object_name(text):
                return text

    mesh_object_names = seed.metadata.get("mesh_object_names")
    if isinstance(mesh_object_names, list):
        for item in mesh_object_names:
            text = str(item or "").strip()
            if text and not _looks_generic_object_name(text):
                return text

    if isinstance(object_names, list):
        for item in object_names:
            text = str(item or "").strip()
            if text:
                return text

    if isinstance(mesh_object_names, list):
        for item in mesh_object_names:
            text = str(item or "").strip()
            if text:
                return text

    dataset_name = str(seed.metadata.get("dataset_name", "") or "").strip()
    if dataset_name:
        return dataset_name
    return "Object_2"


def _preferred_guidance_target(pkg: dict, seed: SeedRecord) -> str:
    candidates = []
    object_names = [str(x or "").strip() for x in seed.metadata.get("object_names", []) if str(x or "").strip()]
    text = " ".join(str(pkg.get(key, "") or "") for key in ("instruction", "task_guidance", "why_this_task_fits_this_seed"))
    for quote_pattern in (r"'([^']+)'", r'"([^"]+)"', r"`([^`]+)`"):
        for match in re.findall(quote_pattern, text):
            if match in object_names and match not in candidates:
                candidates.append(match)
    if candidates:
        return candidates[0]
    return _stable_visible_target(seed)


def _generic_internal_targets(seed: SeedRecord) -> list[str]:
    targets: list[str] = []
    for key in ("mesh_object_names", "object_names"):
        values = seed.metadata.get(key)
        if not isinstance(values, list):
            continue
        for item in values:
            text = str(item or "").strip()
            if text and _looks_generic_object_name(text) and text not in targets:
                targets.append(text)
    return targets


def _replace_target_name(text: str, old: str, new: str) -> str:
    if not text or not old or not new or old == new:
        return text
    quoted_patterns = [
        f'"{old}"',
        f"'{old}'",
        f"`{old}`",
    ]
    for pattern in quoted_patterns:
        if pattern in text:
            text = text.replace(pattern, pattern[:1] + new + pattern[:1])
    return re.sub(rf"\b{re.escape(old)}\b", new, text)


def _rewrite_unstable_targets(pkg: dict, seed: SeedRecord, tool_chain: list[dict] | None) -> dict:
    names = set(_tool_names(tool_chain))
    if "rename_outliner_object" not in names:
        return pkg

    preferred = _stable_visible_target(seed)
    rewritten = dict(pkg)
    for old in _generic_internal_targets(seed):
        if old == preferred:
            continue
        for key in ("instruction", "why_this_task_fits_this_seed", "task_guidance", "verifier_code"):
            value = rewritten.get(key)
            if isinstance(value, str):
                rewritten[key] = _replace_target_name(value, old, preferred)
    return rewritten


def _append_sentence(base: str, sentence: str) -> str:
    base = (base or "").strip()
    sentence = sentence.strip()
    if not sentence:
        return base
    if not base:
        return sentence
    if sentence.lower() in base.lower():
        return base
    if not base.endswith((".", "!", "?")):
        base += "."
    return f"{base} {sentence}"


def _prepend_sentence(base: str, sentence: str) -> str:
    base = (base or "").strip()
    sentence = sentence.strip()
    if not sentence:
        return base
    if not base:
        return sentence
    if sentence.lower() in base.lower():
        return base
    if not sentence.endswith((".", "!", "?")):
        sentence += "."
    return f"{sentence} {base}"


def _tool_guidance_fragments(tool_chain: list[dict] | None, target: str, result_vm_path: str) -> list[str]:
    fragments: list[str] = []
    for tool in tool_chain or []:
        name = str(tool.get("name", "") or "")

        # GUI-only tools
        if name in {"rename_outliner_object", "rename_selected_object"}:
            fragments.append(f"Use the Outliner to locate '{target}', then rename that visible row directly.")
        elif name in {"duplicate_and_move_object", "duplicate_object_and_place"}:
            fragments.append("After duplicating, constrain the move along one axis before confirming.")
        elif name in {"set_material_base_color", "open_material_color_picker"}:
            fragments.append("Use the Material Properties panel to adjust Base Color if the current material is already assigned.")
        elif name == "create_new_material":
            fragments.append("If no suitable material exists yet, use the New Material button in the Material Properties panel.")
        elif name in {"export_selected_object_as_obj", "export_scene_to_obj", "export_scene_to_gltf",
                       "export_gltf", "export_obj"}:
            export_name = Path(result_vm_path).name
            fragments.append(f"Export: save to the Documents folder as '{export_name}'.")
        elif name == "isolate_object_in_local_view":
            fragments.append("If the target is hard to inspect, isolate it temporarily.")
        elif name == "configure_and_render_scene":
            fragments.append(
                "Render+Save procedure: Press F12 (the viewport is replaced by a Render Result editor). "
                "Wait for render to finish. Then look at the header strip at the very top of the rendered image area — "
                "click the 'Image' menu there (first item in that header row), then click 'Save As...'. "
                "In the file browser: type the full path in the top path bar, type the filename at the bottom, "
                "click 'Save As Image'. Do NOT press Esc after F12 — it cancels the render."
            )
        elif name == "set_viewport_shading_mode":
            fragments.append(
                "Viewport shading: Move mouse over the 3D viewport, press Z for the pie menu, "
                "then drag toward the desired mode (UP=Rendered, RIGHT=Material Preview, "
                "DOWN=Wireframe, LEFT=Solid)."
            )
        elif name == "move_object_to_collection":
            fragments.append(
                "Move to collection: Select the object, press M, choose or create the target collection, click OK."
            )
        elif name == "apply_object_transform":
            fragments.append(
                "Apply transforms: Select the object, press Ctrl+A, click 'All Transforms'."
            )
    deduped: list[str] = []
    for fragment in fragments:
        if fragment not in deduped:
            deduped.append(fragment)
    return deduped


def _enrich_task_guidance(
    pkg: dict,
    seed: SeedRecord,
    tool_chain: list[dict] | None,
    result_vm_path: str,
    adapter: AppAdapter | None = None,
) -> str:
    guidance = str(pkg.get("task_guidance", "") or "").strip()
    target = _preferred_guidance_target(pkg, seed)
    names = set(_tool_names(tool_chain))

    if "rename_outliner_object" in names:
        guidance = _prepend_sentence(
            guidance,
            f"The asset usually opens with '{target}' already visible in the Outliner and selected in the viewport, so try renaming that row directly before using search",
        )
        guidance = _append_sentence(
            guidance,
            f"Use the Outliner on the right to locate '{target}'. If it is hard to see, click the Outliner search box and type '{target}'.",
        )
        guidance = _append_sentence(
            guidance,
            "After selecting the row, try F2 to rename it. If F2 does not start renaming, double-click the object name text or use right-click > Rename.",
        )
        guidance = _append_sentence(
            guidance,
            f"If the Outliner still does not enter rename mode, use the Object Properties panel on the right and edit the object name field that currently shows '{target}'.",
        )

    if "enter_edit_mode" in names or "select_object_and_enter_edit_mode" in names:
        guidance = _append_sentence(
            guidance,
            f"Before switching modes, make sure '{target}' is selected in the Outliner or viewport. If Tab does not work, use the Object Mode dropdown at the top-left and choose Edit Mode.",
        )

    if any(name.startswith("export_scene_to_") for name in names):
        export_name = Path(result_vm_path).name
        ext_hint = "glTF 2.0 (.glb/.gltf)" if export_name.endswith((".glb", ".gltf")) else export_name.split(".")[-1].upper()
        guidance = _append_sentence(
            guidance,
            f"For export, use File > Export > {ext_hint}, save to the Documents folder, and name the file '{export_name}'.",
        )

    for fragment in _tool_guidance_fragments(tool_chain, target, result_vm_path):
        guidance = _append_sentence(guidance, fragment)

    if adapter and adapter.name == "vlc":
        seed_path = default_vm_seed_paths(seed, adapter=adapter)["launch_vm_path"]
        result_path = result_vm_path or f"/home/user/Documents/{Path(seed_path).stem}_converted.wav"
        if "vlc_convert_audio_wav" in names:
            guidance = _append_sentence(
                guidance,
                (
                    "Use this exact VLC CLI command for the WAV conversion: "
                    f"`cvlc -I dummy \"{seed_path}\" --sout \"#transcode{{acodec=s16l,channels=2,samplerate=44100}}:"
                    f"std{{access=file,mux=wav,dst='{result_path}'}}\" vlc://quit`. "
                    "Use only native VLC commands for this benchmark task."
                ),
            )
            guidance = _append_sentence(
                guidance,
                "Do not run registry labels such as `vlc_convert_audio_wav` as shell commands; run the exact raw `cvlc` command above.",
            )
        if "vlc_convert_audio_mp3" in names:
            guidance = _append_sentence(
                guidance,
                (
                    "Use this exact VLC CLI command for the MP3 conversion: "
                    f"`cvlc -I dummy \"{seed_path}\" --sout \"#transcode{{acodec=mp3,ab=192,channels=2,samplerate=44100}}:"
                    f"std{{access=file,mux=dummy,dst='{result_path}'}}\" vlc://quit`. "
                    "Use only native VLC commands for this benchmark task."
                ),
            )
            guidance = _append_sentence(
                guidance,
                "Do not run registry labels such as `vlc_convert_audio_mp3` as shell commands; run the exact raw `cvlc` command above.",
            )
        if "vlc_open_media_file" in names and result_path.startswith("/home/user/"):
            guidance = _append_sentence(
                guidance,
                f"Open the converted artifact in VLC with `VLC_VERBOSE=-1 vlc --no-video-title-show \"{result_path}\"` before doing the GUI review step.",
            )
            guidance = _append_sentence(
                guidance,
                "Do not run `vlc_open_media_file` as a shell command; run the exact raw `VLC_VERBOSE=-1 vlc --no-video-title-show ...` command above.",
            )
        if "toggle_playback_loop" in names:
            guidance = _append_sentence(
                guidance,
                "For the GUI step, use VLC's Playback menu or visible loop control to enable repeat/loop mode for the loaded converted file.",
            )
        if "toggle_playlist_panel" in names:
            guidance = _append_sentence(
                guidance,
                "For the GUI step, use View > Playlist to show the playlist panel and confirm the converted file is the loaded item.",
            )
        if "open_audio_effects_panel" in names or "adjust_audio_effects" in names:
            guidance = _append_sentence(
                guidance,
                "For the GUI step, use Tools > Audio Effects and the Equalizer tab; close the dialog after applying the requested setting.",
            )

    # CLI→GUI sync hint: when CLI commands appear in guidance.
    # LibreOffice (Writer/Calc/Impress) operate on the live UNO doc and store
    # to disk on every write — no reload needed.
    if adapter and adapter.name.startswith("libreoffice"):
        return guidance

    if any("cli" in str(s.get("mode", "")) for s in pkg.get("cli_steps", [])):
        reload_hint = (
            "After CLI commands modify the working .drawio file, the GUI may not auto-update. "
            "Use File > Open Recent or reopen the file before continuing with GUI inspection or GUI edits."
            if adapter and adapter.name == "drawio"
            else
            "After CLI commands modify the working file, the GUI may not auto-update. "
            "Reload or reopen the file before continuing with GUI inspection or GUI edits."
        )
        guidance = _append_sentence(
            guidance,
            reload_hint,
        )

    return guidance


def _extract_cli_steps_from_guidance(pkg: dict) -> None:
    """Extract CLI tool invocations from task_guidance into cli_steps list."""
    guidance = pkg.get("task_guidance", "")
    if not guidance:
        return
    # Use already-injected cli_tools from the package
    cli_tools = pkg.get("cli_tools", [])
    tool_names = {t["name"] for t in cli_tools}
    steps = []
    for line in guidance.split("\n"):
        stripped = line.strip().lstrip("0123456789.-) ")
        # Match one or more backticked CLI commands on the same line.
        matched = False
        for cmd in re.findall(r"`([a-z_]+(?:\s+[^`]*)?)`", stripped):
            parts = cmd.split()
            if parts and parts[0] in tool_names:
                steps.append({"mode": "cli", "command": cmd})
                matched = True
        if matched:
            continue
        # Also match bare tool_name at line start
        for tname in tool_names:
            if stripped.startswith(tname + " ") or stripped == tname:
                steps.append({"mode": "cli", "command": stripped})
                break
    pkg["cli_steps"] = steps


def _guidance_mentions_registered_cli(guidance: str, cli_tools: list[dict] | None) -> bool:
    text = str(guidance or "")
    if not text or not cli_tools:
        return False
    tool_names = {
        str(tool.get("name", "")).strip()
        for tool in cli_tools
        if str(tool.get("name", "")).strip()
    }
    if not tool_names:
        return False
    for line in text.splitlines():
        stripped = line.strip().lstrip("0123456789.-) ")
        for cmd in re.findall(r"`([a-z_]+(?:\s+[^`]*)?)`", stripped):
            parts = cmd.split()
            if parts and parts[0] in tool_names:
                return True
        parts = stripped.split()
        if parts and parts[0] in tool_names:
            return True
    return False


_LEGACY_LIBREOFFICE_CLI_TOKENS = (
    ".lo-cli.json",
    "file > revert",
    "reload",
    "reopen",
    "session_undo",
    "session undo",
    "session_history",
    "session history",
)


def _sanitize_libreoffice_cli_guidance(pkg: dict, adapter: AppAdapter | None = None) -> None:
    """Remove stale LibreOffice project-workflow CLI hints from a task package."""
    if not (adapter and adapter.name == "libreoffice"):
        return

    def _clean_text(text: str) -> tuple[str, bool]:
        original = text
        text = re.sub(
            r"`[^`]*\.lo-cli\.json[^`]*`",
            "",
            text,
            flags=re.IGNORECASE,
        )
        parts = re.split(r"(?<=[.!?。])\s+", text)
        kept = []
        for part in parts:
            lowered = part.lower()
            if not part or any(token in lowered for token in _LEGACY_LIBREOFFICE_CLI_TOKENS):
                continue
            kept.append(part)
        cleaned = " ".join(kept).strip()
        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        return cleaned, cleaned != original.strip()

    guidance = str(pkg.get("task_guidance", "") or "")
    if guidance:
        cleaned, removed_legacy_hint = _clean_text(guidance)
        instruction_lower = str(pkg.get("instruction", "") or "").lower()
        has_precise_placement = any(
            phrase in instruction_lower
            for phrase in (
                " after ",
                " under ",
                " before ",
                "inside ",
                "within ",
            )
        )
        if has_precise_placement:
            parts = re.split(r"(?<=[.!?。])\s+", cleaned)
            cleaned = " ".join(
                part for part in parts
                if not (
                    "libreoffice_writer_add_" in part
                    and ("append" in part.lower() or "fallback" in part.lower() or "you can use the cli" in part.lower())
                )
            ).strip()
        if removed_legacy_hint:
            cleaned = _append_sentence(
                cleaned,
                "For LibreOffice CLI, use only the listed registry aliases such as `libreoffice_writer_list`; the runner expands them to the current open ODT file.",
            )
        pkg["task_guidance"] = cleaned

    if isinstance(pkg.get("cli_steps"), list):
        pkg["cli_steps"] = [
            step for step in pkg["cli_steps"]
            if ".lo-cli.json" not in str(step.get("command", "")).lower()
        ]


def _extract_explicit_export_path(instruction: str) -> str | None:
    """Extract an explicit /home/user/... export path from instruction text."""
    m = re.search(r"(/home/user/(?:Desktop|Documents|Downloads)/[A-Za-z0-9_./ -]+\.\w+)", instruction)
    return m.group(1).strip() if m else None


def _detect_new_file_instruction(instruction: str, adapter: AppAdapter | None = None) -> str | None:
    """Detect if instruction asks to create a new file and return its path.

    Returns the /home/user/Documents/<filename> path if the instruction clearly
    asks to create a new file, otherwise None.
    """
    if not instruction:
        return None
    lowered = instruction.lower()
    # Only handle draw.io for now
    if adapter and adapter.name != "drawio":
        return None
    # Patterns like "Create a new draw.io file called X.drawio"
    # or "Create a new file named X.drawio"
    patterns = [
        r"create\s+(?:a\s+)?(?:new\s+)?(?:draw\.?io\s+)?(?:file|diagram)\s+(?:called|named|titled)\s+['\"]?([A-Za-z0-9_. -]+\.drawio)['\"]?",
        r"create\s+(?:a\s+)?(?:new\s+)?['\"]?([A-Za-z0-9_. -]+\.drawio)['\"]?",
    ]
    for pattern in patterns:
        m = re.search(pattern, lowered)
        if m:
            filename = m.group(1).strip().strip("'\"")
            # Restore original case from instruction
            orig_match = re.search(re.escape(filename), instruction, re.IGNORECASE)
            if orig_match:
                filename = orig_match.group(0)
            return f"/home/user/Documents/{filename}"
    return None


def _canonicalize_task_package(task_package: dict, seed: SeedRecord, tool_chain: list[dict] | None = None, adapter: AppAdapter | None = None) -> dict:
    pkg = _rewrite_unstable_targets(dict(task_package), seed, tool_chain)
    vm_paths = default_vm_seed_paths(seed, adapter=adapter)
    pkg["seed_id"] = seed.seed_id
    pkg["seed_resource"] = build_seed_resource_spec(seed, adapter=adapter)
    pkg["light_setup_spec"] = build_light_setup_spec(seed, adapter=adapter)
    pkg.setdefault("snapshot", "desktop")
    pkg.setdefault("source", "file_based_synthesis")
    app_name = adapter.name if adapter else "blender"
    pkg["related_apps"] = [app_name]
    if not isinstance(pkg.get("evaluator"), dict):
        pkg["evaluator"] = {"kind": "python_verifier", "entrypoint": "verify"}
    else:
        evaluator = dict(pkg["evaluator"])
        evaluator.setdefault("kind", "python_verifier")
        evaluator.setdefault("entrypoint", "verify")
        pkg["evaluator"] = evaluator

    if _is_export_task(pkg, tool_chain):
        if adapter and adapter.name == "libreoffice":
            # LibreOffice tasks are judged primarily from the natural task
            # instruction and trajectory. Preserve the model's chosen artifact
            # contract instead of rewriting edit-plus-export tasks into a
            # verifier-specific path scheme.
            result_vm_path = pkg.get("result_vm_path")
            expected = pkg.get("expected")
            expected_export_path = ""
            if isinstance(expected, dict) and isinstance(expected.get("export_vm_path"), str):
                expected_export_path = expected["export_vm_path"]
            if not isinstance(result_vm_path, str) or not result_vm_path.startswith("/"):
                pkg["result_vm_path"] = (
                    expected_export_path
                    if expected_export_path.startswith("/")
                    else vm_paths["launch_vm_path"]
                )
        else:
            export_result = _infer_export_result_vm_path(pkg, seed, tool_chain, adapter=adapter)
            # If the LLM already specified a consistent export path in both instruction
            # and verifier_code, respect that instead of overriding with Documents path.
            instruction = str(pkg.get("instruction", "") or "")
            verifier_code = str(pkg.get("verifier_code", "") or "")
            llm_export_path = _extract_explicit_export_path(instruction)
            if llm_export_path and llm_export_path in verifier_code:
                export_result = llm_export_path
            if _drawio_needs_editable_result(pkg, tool_chain, adapter=adapter):
                pkg["result_vm_path"] = vm_paths["launch_vm_path"]
                expected = dict(pkg.get("expected") or {"type": "rule", "rules": {}})
                expected.setdefault("type", "rule")
                expected.setdefault("rules", {})
                expected["export_vm_path"] = export_result
                pkg["expected"] = expected
            else:
                pkg["result_vm_path"] = export_result
            instruction = str(pkg.get("instruction", "") or "").strip()
            export_name = Path(export_result).name
            # Only append export path hint if instruction doesn't already mention it
            if export_name.lower() not in instruction.lower() and export_result.lower() not in instruction.lower():
                folder = Path(export_result).parent.name
                pkg["instruction"] = _append_sentence(
                    instruction,
                    f"Save the exported file as '{export_name}' in the {folder} folder.",
                )
    else:
        result_vm_path = pkg.get("result_vm_path")
        launch_vm_path = vm_paths["launch_vm_path"]
        # Detect "create a new file" tasks: if instruction mentions creating a
        # new file with a specific name, honour that path instead of forcing
        # result_vm_path back to the seed file.
        new_file_path = _detect_new_file_instruction(pkg.get("instruction", ""), adapter)
        if new_file_path:
            pkg["result_vm_path"] = new_file_path
        elif (
            not isinstance(result_vm_path, str)
            or not result_vm_path.startswith("/")
            or (result_vm_path != launch_vm_path and not _text_mentions_path(pkg, result_vm_path))
        ):
            pkg["result_vm_path"] = vm_paths["launch_vm_path"]

    # Inject CLI tool definitions from adapter registry (app-specific)
    cli_registry = adapter.get_cli_registry() if adapter else []
    if cli_registry:
        pkg["cli_tools"] = [
            {
                "name": t["name"],
                "description": t["description"],
                "usage": t.get("usage", ""),
                "params": dict(t.get("params", {})),
            }
            for t in cli_registry
        ]

    pkg["task_guidance"] = _enrich_task_guidance(
        pkg,
        seed,
        tool_chain,
        str(pkg.get("result_vm_path", "")),
        adapter=adapter,
    )
    _sanitize_libreoffice_cli_guidance(pkg, adapter=adapter)

    if adapter and adapter.name == "vlc":
        guidance = str(pkg.get("task_guidance", "") or "")
        guidance = guidance.replace(
            "After CLI commands modify the working file, the GUI will not auto-update. Use File > Revert before continuing with GUI inspection or GUI edits.",
            "",
        ).replace(
            "Use File > Revert before continuing with GUI inspection or GUI edits.",
            "",
        ).replace(
            "File > Revert",
            "open the output file in VLC",
        ).strip()
        pkg["task_guidance"] = guidance
        if _guidance_mentions_registered_cli(pkg.get("task_guidance", ""), pkg.get("cli_tools", [])):
            pkg["task_guidance"] = _append_sentence(
                str(pkg.get("task_guidance", "") or ""),
                "For VLC, `cvlc` writes a separate output artifact on disk; inspect it with shell commands or open that output file in VLC for GUI review.",
            )
    elif (
        not (adapter and adapter.name.startswith("libreoffice"))
        and not (adapter and adapter.name == "audacity")
        and _guidance_mentions_registered_cli(pkg.get("task_guidance", ""), pkg.get("cli_tools", []))
    ):
        pkg["task_guidance"] = _append_sentence(
            str(pkg.get("task_guidance", "") or ""),
            "After CLI commands modify the working file, the GUI will not auto-update. Use File > Revert before continuing with GUI inspection or GUI edits.",
        )

    if cli_registry:
        # Extract CLI steps from task_guidance (lines matching tool_name patterns)
        _extract_cli_steps_from_guidance(pkg)

    if adapter:
        pkg = adapter.postprocess_task_package(pkg, seed, tool_chain)
        if cli_registry:
            _extract_cli_steps_from_guidance(pkg)

    return pkg


class TaskPackageSynthesisStep(SynthStep):
    """Generate a single task package for one seed-aware tool chain."""

    name = "task_package_synthesis"

    def build_messages(self, ctx: dict) -> list[dict]:
        seed: SeedRecord | None = ctx.get("seed_record")
        if seed is None:
            raise ValueError("ctx['seed_record'] is required")

        adapter: AppAdapter | None = ctx.get("adapter")
        app_description = ctx.get("app_description", "Blender")
        tool_chain = ctx.get("tool_chain", [])
        exploration_reasoning = ctx.get("exploration_reasoning", "")
        semantic_summary = ctx.get("seed_semantic_summary") or {}
        support_runs = ctx.get("support_runs") or []

        # Use adapter's prompt if available, else default
        prompt_template = adapter.get_synthesis_prompt() if adapter else PROMPT
        # CLI tool registry: only inject if adapter provides CLI tools
        cli_tools_text = ""
        if adapter and adapter.get_cli_registry():
            cli_tools_text = format_tools_short(adapter.get_cli_registry())
        prompt = (
            prompt_template
            .replace("SEED_INFO", seed.to_prompt_block())
            .replace("SEED_SEMANTIC_SUMMARY", json.dumps(semantic_summary, ensure_ascii=False) if semantic_summary else "(none)")
            .replace("APP_DESCRIPTION", app_description)
            .replace("TOOL_CHAIN", _format_tool_chain(tool_chain))
            .replace("EXPLORATION_REASONING", exploration_reasoning or "(none)")
            .replace("SUPPORT_RUNS", json.dumps(support_runs, ensure_ascii=False, indent=2) if support_runs else "(none)")
            .replace("CLI_TOOL_REGISTRY", cli_tools_text)
        )
        prompt = prompt.rstrip() + _format_seed_bound_context(
            seed=seed,
            adapter=adapter,
            tool_chain=tool_chain,
            app_description=app_description,
            exploration_reasoning=exploration_reasoning,
            semantic_summary=semantic_summary,
            support_runs=support_runs,
            cli_tools_text=cli_tools_text,
        )
        prompt = prompt.rstrip() + _COMMON_CONSISTENCY_REQUIREMENTS

        content: list[dict] = [{"type": "text", "text": prompt}]
        for url in ctx.get("image_data_urls", []):
            content.append({"type": "image_url", "image_url": {"url": url}})
        return [{"role": "user", "content": content}]

    def parse_response(self, raw: str, ctx: dict) -> dict:
        seed: SeedRecord | None = ctx.get("seed_record")
        adapter: AppAdapter | None = ctx.get("adapter")
        if seed is None:
            return {
                "task_package": {},
                "task_package_errors": ["missing_seed_record"],
                "task_package_warnings": [],
            }
        if not (raw or "").strip():
            logger.warning(f"[{self.name}] empty LLM response")
            return {
                "task_package": {},
                "task_package_errors": ["empty_llm_response"],
                "task_package_warnings": [],
            }
        try:
            task_package = _parse_json_block(raw)
        except Exception as exc:
            logger.warning(f"[{self.name}] failed to parse task package JSON: {exc}")
            return {
                "task_package": {},
                "task_package_errors": [f"json_parse_error: {exc}"],
                "task_package_warnings": [],
            }

        task_package = _canonicalize_task_package(task_package, seed, ctx.get("tool_chain"), adapter=adapter)
        warnings = validate_task_package(task_package)
        if adapter is not None:
            warnings.extend(adapter.validate_export_task(task_package))
        warnings.extend(_validate_tool_chain_coverage(task_package, ctx.get("tool_chain"), adapter=adapter))
        return {
            "task_package": task_package,
            "task_package_errors": [],
            "task_package_warnings": warnings,
            "_raw_task_package_synthesis": raw,
        }

    def display(self, result: dict, console: Console) -> None:
        pkg = result.get("task_package", {})
        errors = result.get("task_package_errors", [])
        warnings = result.get("task_package_warnings", [])
        lines = [
            f"seed_id     : {pkg.get('seed_id', '')}",
            f"instruction : {pkg.get('instruction', '')[:120]}",
            f"setup_files : {len(pkg.get('light_setup_spec', {}).get('files_to_place', []))}",
            f"errors      : {len(errors)}",
            f"warnings    : {len(warnings)}",
        ]
        if errors:
            lines.append("")
            lines.extend(f"- {err}" for err in errors[:8])
        elif warnings:
            lines.append("")
            lines.extend(f"- {warn}" for warn in warnings[:8])
        console.print(
            Panel("\n".join(lines), title="[bold]task_package_synthesis[/bold]", border_style="cyan")
        )
