"""Tool family inference and pool enrichment for file-based synthesis."""
from __future__ import annotations
from typing import Any


def _tool_text(tool: dict[str, Any]) -> str:
    return f"{tool.get('name', '')} {tool.get('description', '')}".lower()


def _infer_tool_families(tool: dict[str, Any]) -> list[str]:
    text = _tool_text(tool)
    families: list[str] = []
    rules = [
        ("rename", ["rename"]),
        ("material", ["material", "base color", "shader", "color picker", "shading"]),
        ("style", ["style", "fill color", "stroke color", "font", "dashed", "rounded"]),
        ("layout", ["align", "distribute", "spacing", "auto-layout", "layout", "arrange"]),
        ("transform", ["scale", "transform", "location", "rotation", "origin"]),
        ("visibility", ["frame", "view", "visibility", "isolate", "zoom"]),
        ("structure", ["outliner", "hierarchy", "mesh part", "collection"]),
        ("duplicate", ["duplicate", "copy"]),
        ("organize", ["organize", "move object", "collection", "cleanup"]),
        ("export", ["export", "save as", "save scene", "write file"]),
        ("render", ["render", "samples", "resolution", "engine"]),
        ("animation", ["keyframe", "animation", "frame range", "fps"]),
        ("camera", ["camera", "focal", "lens"]),
        ("light", ["light", "lamp", "sun", "spot", "area"]),
        ("modifier", ["modifier", "subdivision", "bevel", "boolean"]),
        ("scene", ["scene new", "scene open", "scene save", "scene info"]),
    ]
    for family, hints in rules:
        if any(hint in text for hint in hints):
            families.append(family)
    # CLI tool name prefix matching
    name = str(tool.get("name", "") or "").lower()
    cli_prefix_map = {
        # Legacy blender_ prefix (from cli-anything-blender.json)
        "blender_object_": "structure",
        "blender_material_": "material",
        "blender_modifier_": "modifier",
        "blender_camera_": "camera",
        "blender_light_": "light",
        "blender_animation_": "animation",
        "blender_render_": "render",
        "blender_scene_": "scene",
        # New registry names (without blender_ prefix)
        "object_": "structure",
        "material_": "material",
        "modifier_": "modifier",
        "camera_": "camera",
        "light_": "light",
        "animation_": "animation",
        "render_": "render",
        "export_": "export",
        # draw.io registry names
        "drawio_shape_": "structure",
        "drawio_connect_": "structure",
        "drawio_page_": "scene",
        "drawio_project_": "scene",
        "drawio_export_": "export",
    }
    for prefix, family in cli_prefix_map.items():
        if name.startswith(prefix) and family not in families:
            families.append(family)
    return families or ["generic"]


def _family_goal_hints(families: list[str]) -> list[str]:
    mapping = {
        "rename": "structure_visibility",
        "transform": "structure_visibility",
        "visibility": "structure_visibility",
        "structure": "structure_visibility",
        "material": "material_appearance",
        "style": "drawio_style_formatting",
        "layout": "drawio_export_organization",
        "duplicate": "organization_export",
        "organize": "organization_export",
        "export": "organization_export",
        "render": "modifier_render_animation",
        "animation": "modifier_render_animation",
        "camera": "modifier_render_animation",
        "light": "modifier_render_animation",
        "modifier": "modifier_render_animation",
        "scene": "organization_export",
    }
    goals: list[str] = []
    for family in families:
        goal = mapping.get(family)
        if goal and goal not in goals:
            goals.append(goal)
    return goals


def _enrich_tool_pool(tool_pool: list[dict[str, Any]], filtered_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_name = {tool.get("name", ""): tool for tool in filtered_tools}
    enriched: list[dict[str, Any]] = []
    for tool in tool_pool:
        merged_from = tool.get("merged_from", []) or [tool.get("name", "")]
        source_tools = [by_name[name] for name in merged_from if name in by_name]
        families = _infer_tool_families(tool)
        goals = list(tool.get("goal_hints", []) or [])
        source_seed_ids: list[str] = []
        for src in source_tools:
            for family in _infer_tool_families(src):
                if family not in families:
                    families.append(family)
            goal_name = str(src.get("goal_name", "") or "")
            if goal_name and goal_name not in goals:
                goals.append(goal_name)
            seed_id = str(src.get("seed_id", "") or "")
            if seed_id and seed_id not in source_seed_ids:
                source_seed_ids.append(seed_id)
        for goal_name in _family_goal_hints(families):
            if goal_name not in goals:
                goals.append(goal_name)
        enriched.append({
            **tool,
            "families": families,
            "goal_hints": goals,
            "source_seed_ids": source_seed_ids,
        })
    return enriched


def _is_navigation_tool(tool: dict[str, Any]) -> bool:
    name = str(tool.get("name", "") or "").lower()
    navigation_tokens = (
        "enter_",
        "switch_",
        "open_",
        "expand_",
        "frame_",
        "isolate_",
        "select_",
    )
    direct_navigation_names = {
        "enter_material_shading_workspace",
        "enter_material_preview_mode",
        "switch_blender_workspace",
        "enable_scene_world_shading",
        "set_object_shading_mode",
        "open_material_color_picker",
        "expand_collection_and_select_child",
        "isolate_object_in_local_view",
    }
    return name.startswith(navigation_tokens) or name in direct_navigation_names


def _is_cli_tool(tool: dict[str, Any]) -> bool:
    """Return True if a tool is a CLI tool (has 'usage' field or 'blender_' prefix)."""
    return bool(tool.get("usage")) or str(tool.get("name", "")).startswith("blender_")


def _substantive_tool_count(chain: list[dict[str, Any]]) -> int:
    return sum(1 for tool in chain if not _is_navigation_tool(tool))


def _chain_workflow_score(chain: list[dict[str, Any]]) -> int:
    families = {family for tool in chain for family in tool.get("families", [])}
    substantive = _substantive_tool_count(chain)
    score = 0

    if substantive >= 2:
        score += 4
    elif substantive == 1:
        score += 1
    else:
        score -= 4

    if "export" in families:
        score += 2
    if "duplicate" in families:
        score += 2
    if "transform" in families:
        score += 2
    if "material" in families:
        score += 2
    if "rename" in families:
        score += 2
    if "render" in families:
        score += 2
    if "modifier" in families:
        score += 2
    if "animation" in families:
        score += 2
    if "camera" in families:
        score += 2
    if "light" in families:
        score += 2

    if "visibility" in families or "structure" in families:
        score += 1

    # Diversity bonus: chains covering 3+ substantive families get extra points
    substantive_families = families & {"material", "transform", "modifier", "animation", "export", "render", "camera", "light"}
    if len(substantive_families) >= 3:
        score += 3

    if substantive == 0:
        score -= 6
    if substantive == 1 and ("export" not in families and "duplicate" not in families and "material" not in families and "rename" not in families and "transform" not in families):
        score -= 4

    return score
