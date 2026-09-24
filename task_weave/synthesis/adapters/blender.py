"""Blender application adapter — extracted from existing pipeline code."""

from __future__ import annotations

import json
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.seed_manifest import SeedRecord


# ---------------------------------------------------------------------------
# Blender-specific introspection helpers (moved from explore/introspection.py)
# ---------------------------------------------------------------------------


def _build_local_introspection_script(seed_path: str, output_path: str, fmt: str) -> str:
    if fmt.lower() == "glb":
        load_code = f'bpy.ops.import_scene.gltf(filepath=r"{seed_path}")'
    else:
        load_code = f'bpy.ops.wm.open_mainfile(filepath=r"{seed_path}")'
    return f"""import bpy, json, os
bpy.ops.wm.read_factory_settings(use_empty=True)
{load_code}
scene = bpy.context.scene
objects = list(bpy.data.objects)
mesh_objects = [obj for obj in objects if obj.type == 'MESH']
materials = list(bpy.data.materials)
collections = list(bpy.data.collections)
summary = {{
    "object_count": len(objects),
    "mesh_object_count": len(mesh_objects),
    "material_count": len(materials),
    "collection_count": len(collections),
    "light_count": sum(1 for obj in objects if obj.type == 'LIGHT'),
    "camera_count": sum(1 for obj in objects if obj.type == 'CAMERA'),
    "armature_count": sum(1 for obj in objects if obj.type == 'ARMATURE'),
    "animation_count": len(bpy.data.actions),
    "object_names": [obj.name for obj in objects[:20]],
    "mesh_object_names": [obj.name for obj in mesh_objects[:20]],
    "material_names": [mat.name for mat in materials[:20]],
    "collection_names": [col.name for col in collections[:20]],
}}
with open(r"{output_path}", "w", encoding="utf-8") as f:
    json.dump(summary, f, ensure_ascii=False, indent=2)
"""


def _read_glb_json_document(seed_path: str) -> dict[str, Any]:
    path = Path(seed_path)
    raw = path.read_bytes()
    if len(raw) < 20:
        raise ValueError(f"Invalid GLB file (too small): {seed_path}")
    magic, version, total_length = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF":
        raise ValueError(f"Invalid GLB magic: {seed_path}")
    if total_length > len(raw):
        raise ValueError(f"Invalid GLB length: {seed_path}")
    chunk_length, chunk_type = struct.unpack_from("<II", raw, 12)
    if chunk_type != 0x4E4F534A:
        raise ValueError(f"GLB first chunk is not JSON: {seed_path}")
    json_start = 20
    json_end = json_start + chunk_length
    return json.loads(raw[json_start:json_end].decode("utf-8"))


def _glb_node_name(node: dict[str, Any], fallback: str) -> str:
    name = node.get("name")
    if isinstance(name, str) and name.strip():
        return name
    return fallback


def _summarize_glb_document(doc: dict[str, Any]) -> dict[str, Any]:
    scenes = doc.get("scenes") or []
    nodes = doc.get("nodes") or []
    meshes = doc.get("meshes") or []
    materials = doc.get("materials") or []
    textures = doc.get("textures") or []
    images = doc.get("images") or []
    animations = doc.get("animations") or []
    cameras = doc.get("cameras") or []
    skins = doc.get("skins") or []
    accessors = doc.get("accessors") or []
    extensions_used = doc.get("extensionsUsed") or []
    scene_names = []
    for idx, scene in enumerate(scenes[:20]):
        if isinstance(scene, dict):
            scene_names.append(scene.get("name") or f"Scene_{idx}")

    mesh_node_names: list[str] = []
    light_count = 0
    for idx, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        if "mesh" in node and len(mesh_node_names) < 20:
            mesh_node_names.append(_glb_node_name(node, f"Node_{idx}"))
        if "extensions" in node and isinstance(node["extensions"], dict):
            if "KHR_lights_punctual" in node["extensions"]:
                light_count += 1

    return {
        "introspection_source": "glb_json",
        "scene_count": len(scenes),
        "node_count": len(nodes),
        "mesh_count": len(meshes),
        "object_count": len(nodes),
        "mesh_object_count": sum(1 for node in nodes if isinstance(node, dict) and "mesh" in node),
        "material_count": len(materials),
        "texture_count": len(textures),
        "image_count": len(images),
        "collection_count": len(scenes),
        "light_count": light_count,
        "camera_count": len(cameras),
        "armature_count": len(skins),
        "animation_count": len(animations),
        "accessor_count": len(accessors),
        "extensions_used": [str(item) for item in extensions_used[:20]],
        "object_names": [
            _glb_node_name(node, f"Node_{idx}")
            for idx, node in enumerate(nodes[:20])
            if isinstance(node, dict)
        ],
        "mesh_object_names": mesh_node_names,
        "material_names": [
            str(mat.get("name") or f"Material_{idx}")
            for idx, mat in enumerate(materials[:20])
            if isinstance(mat, dict)
        ],
        "collection_names": [str(name) for name in scene_names],
    }


def _build_capture_focus_script() -> str:
    return """import bpy
import mathutils

def _pick_target_mesh():
    mesh_objects = [obj for obj in bpy.data.objects if obj.type == 'MESH']
    if not mesh_objects:
        return None

    def _score(obj):
        dims = getattr(obj, 'dimensions', None)
        if dims is None:
            return 0.0
        return float(dims.x) * float(dims.y) * float(dims.z)

    mesh_objects.sort(key=_score, reverse=True)
    return mesh_objects[0]

def _bbox_center_world(obj):
    corners = [obj.matrix_world @ mathutils.Vector(corner) for corner in obj.bound_box]
    center = mathutils.Vector((0.0, 0.0, 0.0))
    for corner in corners:
        center += corner
    return center / max(len(corners), 1)

def _focus_loaded_asset():
    target = _pick_target_mesh()
    if target is None:
        return None

    try:
        bpy.ops.object.select_all(action='DESELECT')
    except Exception:
        pass

    try:
        target.select_set(True)
        bpy.context.view_layer.objects.active = target
    except Exception:
        return None

    for window in bpy.context.window_manager.windows:
        screen = window.screen
        if screen is None:
            continue
        for area in screen.areas:
            if area.type != 'VIEW_3D':
                continue
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if region is None:
                continue
            space = area.spaces.active
            region_3d = getattr(space, 'region_3d', None)
            if region_3d is not None:
                try:
                    max_dim = max(float(target.dimensions.x), float(target.dimensions.y), float(target.dimensions.z), 0.01)
                    region_3d.view_perspective = 'PERSP'
                    region_3d.view_location = _bbox_center_world(target)
                    region_3d.view_distance = max(max_dim * 2.5, 2.5)
                    region_3d.view_rotation = mathutils.Euler((1.05, 0.0, 0.78), 'XYZ').to_quaternion()
                except Exception:
                    pass

            try:
                with bpy.context.temp_override(window=window, area=area, region=region):
                    bpy.ops.view3d.view_all(center=False)
                if region_3d is not None:
                    max_dim = max(float(target.dimensions.x), float(target.dimensions.y), float(target.dimensions.z), 0.01)
                    region_3d.view_location = _bbox_center_world(target)
                    region_3d.view_distance = max(max_dim * 2.5, 2.5)
            except Exception:
                pass

            try:
                if hasattr(space, 'clip_end'):
                    space.clip_end = max(float(space.clip_end), 10000.0)
            except Exception:
                pass
            try:
                if hasattr(space, 'shading'):
                    space.shading.type = 'MATERIAL' if bpy.data.materials else 'SOLID'
            except Exception:
                pass
    return None

bpy.app.timers.register(_focus_loaded_asset, first_interval=1.0)
"""


def _build_prepare_glb_shell(vm_source_path: str, vm_blend_path: str) -> str:
    return (
        "set -e\n"
        "cat > /tmp/_file_based_prepare_glb.py <<'PY'\n"
        "import bpy\n"
        "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
        f"bpy.ops.import_scene.gltf(filepath=r'{vm_source_path}')\n"
        f"bpy.ops.wm.save_as_mainfile(filepath=r'{vm_blend_path}')\n"
        "PY\n"
        "blender --background --python /tmp/_file_based_prepare_glb.py"
    )


# ---------------------------------------------------------------------------
# Blender synthesis prompt (moved from synthesize/task_package_synthesis.py)
# ---------------------------------------------------------------------------

BLENDER_SYNTHESIS_PROMPT = """\
You are designing a file-based desktop GUI benchmark task for Blender.

You are given:
- a specific seed asset file that will exist before the task starts
- screenshots from exploring this seed in Blender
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

Requirements:
1. The task must be grounded in this exact seed file.
2. The instruction must read like a natural user request.
2a. The instruction must describe the desired final result, not a click-by-click recipe. Do not write instructions like "click X, press Y, then switch to Z". Put operational hints in `task_guidance`, not in `instruction`.
3. The task must plausibly require the given tool chain in order.
3b. Prefer tasks that use one or two coherent edits that are directly supported by the seed metadata and the supporting exploration runs.
3c. Optimize for reliability, not maximum difficulty. Prefer tasks that a competent GUI agent can complete from the initial screen state in roughly 6-10 actions.
3d. Prefer concrete, easy-to-anchor operations such as renaming a clearly visible Outliner object, changing a visible material property, toggling visibility, or exporting to a clearly named file.
3e. Avoid tasks that depend on ambiguous hierarchy traversal, repeated expansion clicks, or fragile mode switches unless the supporting exploration evidence clearly shows those controls and states.
3f. Navigation-only tools such as selecting an item, changing views or workspaces, framing a target, or isolating a region are supporting steps, not final user goals. Every task must end in at least one persistent scene/file change such as duplicate+move, transform, rename, material edit, visibility change, or export.
4. The setup must stay light: only place the seed file, prepare it if the format requires it, and launch Blender with the prepared scene.
5. The evaluator must be a Python verifier with entrypoint `verify`.
6. The verifier must check meaningful properties of the final file or exported result.
6a. Do not stop at file existence or a magic header check. For export tasks, also verify at least one task-specific semantic property.
6b. Prefer a small verification rubric with 2-4 explicit checks and partial credit, for example: file exists, format/import is valid, semantic edit is present, stale/original state is absent.
6c. If the task edits an object name, material, visibility, transform, or collection membership, the verifier must inspect that exact change.
6d. Choose the result contract that matches the operation type:
    - If the requested semantic result can be judged directly from the exported artifact, such as exported object presence, exported mesh count, exported material assignment, exported light/camera presence, or other properties preserved in the exported file, set `result_vm_path` to the exported file and make `verifier_code` inspect only `result`.
    - If the requested semantic result depends on Blender-internal scene state that is not reliably preserved in `.glb`, `.gltf`, or `.obj`, such as collection membership, modifier stack/parameters, render settings, animation timeline/keyframes, or other scene-organization state, you MUST set `result_vm_path` to the saved `.blend` file and inspect that `.blend` in the verifier.
    - If the task requires both internal scene edits and an export, you MUST use a two-artifact contract: set `result_vm_path` to the saved `.blend` file, set `expected.export_vm_path` to the exported file path, and have `verifier_code` inspect both the editable `.blend` result and `expected["export_vm_path"]`.
    - Never hardcode a second `/home/user/Documents/...` path in `verifier_code`. Any additional artifact MUST be declared in `expected` and read from `expected`.
6e. Match the verifier rubric to the artifact type instead of checking Blender-internal state in the wrong file:
    - For `.blend` result tasks, verify the exact internal edit requested, such as collection membership, modifier presence/parameters, render settings, animation/keyframe state, or scene organization.
    - For `.glb`, `.gltf`, or `.obj` result tasks, verify only properties that remain observable after export, such as object existence/count, exported geometry consequences, exported material assignments, exported transforms, or exported lights/cameras when the format preserves them.
    - Do not require collection membership, modifier stack details, current selection, viewport framing, workspace choice, Local View state, or other transient/internal editor state when the verifier is inspecting only an exported artifact.
6f. For edit-plus-export tasks, make the semantic edit checks worth most of the score and keep the export-file existence/header check a smaller separate check. The unchanged original seed should score 0.0, or at most a tiny malformed-file guard score below 0.1.
6g. Do not use transient UI state such as "Shading workspace active", "object currently selected", or "Local View is on" as the main success condition unless those states directly support a persistent edit that is also verified.
6h. Treat the verifier contract as a hard constraint, not a suggestion:
    - First decide what file a correct verifier must inspect.
    - Then write the instruction and `result_vm_path` to match that file contract.
    - Do NOT write an export-only task if the success condition actually depends on `.blend`-only state.
    - If you cannot express the requested success condition using only the exported artifact, do not pretend that the export artifact is sufficient; you MUST switch to a `.blend` or two-artifact contract instead.
6i. Common bad patterns to avoid:
    - BAD: instruction asks for moving an object into a collection, `result_vm_path` is `foo.glb`, and verifier checks collection membership after importing `foo.glb`
    - BAD: instruction asks for adding/configuring an Array/Bevel/Subdivision modifier, `result_vm_path` is `foo.glb`, and verifier checks `obj.modifiers` on the exported file
    - BAD: instruction asks for render settings or animation timeline edits, `result_vm_path` is `foo.glb`, and verifier checks those settings on the exported artifact
    - GOOD: use `.blend` as `result_vm_path` for Blender-internal state, and add `expected.export_vm_path` only when export is an additional deliverable
6j. When in doubt, prefer a verifier that checks fewer things correctly over a verifier that checks the wrong semantic layer. A strict but semantically wrong verifier is a bad benchmark.
7. The verifier code will be executed by normal `python3` on the VM, not inside Blender. Do NOT assume `import bpy` works directly; if Blender inspection is needed, call `blender --background --python ...` from subprocess.
7a. When calling Blender from subprocess, prefer writing a temporary Python script that prints machine-readable JSON to stdout, then parse that JSON in the verifier.
7b. The verifier should be readable production code with explicit comments for each check and clear fallback behavior on subprocess/import errors.
8. The verifier must stay consistent with the task contract.
8a. The verifier should usually use its `result` argument as the path to inspect.
8b. If you choose to hardcode an explicit `/home/user/Documents/...` path inside the verifier, that path must exactly match `result_vm_path` and the path described in the instruction.
8c. If the task exports a new file, set `result_vm_path` to the exported file path and make sure the instruction names that exported file clearly.
8d. If the task does not export a new file, set `result_vm_path` to the saved `.blend` file path and verify that file.
8e. Good verifier pattern:
    `if not result or not os.path.exists(result): return 0.0`
    `# inspect result here`
8f. Also acceptable when kept consistent:
    `target = "/home/user/Documents/foo.glb"`
8g. Bad verifier pattern:
    instruction says `foo.glb`, `result_vm_path` says `bar.glb`, and verifier checks `baz.glb`
8h. Good verifier pattern for semantic checks: inspect the exported file or prepared blend, collect structured facts such as object names/material values/mesh counts, then score against the requested edit.
8i. If the task asks for export plus a Blender-internal edit, keep the internal edit in the saved `.blend` contract and store the exported path in `expected.export_vm_path` instead of forcing every check onto the exported artifact.
8j. Before finalizing the JSON, explicitly self-check:
    - Does `instruction` describe a result that can really be verified from `result_vm_path`?
    - Does `verifier_code` inspect the same semantic layer that the instruction asks for?
    - Would the unchanged seed score 0.0?
    - If the answer to any of these is no, rewrite the task package before returning it.
8k. Additional hard self-check:
    - If `verifier_code` checks collection membership, modifiers, render settings, or animation/keyframe state, then `result_vm_path` MUST be a `.blend` file.
    - If `result_vm_path` is `.glb`, `.gltf`, or `.obj`, then `verifier_code` MUST NOT rely on collection membership, `obj.modifiers`, `bpy.data.collections`, `scene.render`, `bpy.data.actions`, `keyframe`, or similar Blender-internal state.
9. Keep the setup deterministic; do not invent extra assets unless absolutely necessary.
10. The seed file will already be loaded when the task starts. Do NOT ask the agent to open/import the file manually.
11. If dataset annotations are available, use them as a semantic prior for what the asset is, but prefer screenshots and structural metadata when they conflict.
12. The task guidance should make the task easier, not just restate it.
12a. Use `task_guidance` as a likely solution sketch derived from the tool definitions: mention the likely first anchor, likely panels/menus/views to use, and one fallback if the first interaction does not work.
12b. Keep `instruction` concise and outcome-focused. Put path-specific or control-specific advice in `task_guidance`.
13. Prefer task instructions that name the exact visible target object when possible, for example `Object_2` or `Sketchfab_model`.
14. The agent has access to CLI tools that execute Blender Python commands headlessly.
14a. For each substantive edit in the tool chain that has a matching entry in `Available CLI Tools`, \
you may include the corresponding CLI command in `task_guidance`. Only use the exact tool names and \
parameter names listed there. If no matching CLI tool is listed, keep that step as GUI guidance instead of inventing a new CLI alias. Always wrap each CLI command in backticks so it is machine-readable. Use the tool name + parameters format:
    Step N (CLI): `material_create --name RedMetal --color 1,0,0,1 --metallic 0.9`
    Step M (GUI): visually verify the material in the viewport (File > Revert first)
    Step N+1 (CLI): `object_list` (verify changes)
14b. The `instruction` should remain outcome-focused — describe the desired result, not the method.
14c. GUI steps in guidance are for: visual verification, drag-based interactions, or operations \
without a CLI equivalent.
14d. Always end guidance with a CLI verification step (e.g., `object_list` or a property check).

## Available CLI Tools

CLI_TOOL_REGISTRY

Return ONLY one JSON block in this shape:
```json
{
  "instruction": "natural language task that starts from an already-open scene",
  "why_this_task_fits_this_seed": "one concise sentence",
  "seed_id": "seed identifier",
  "seed_resource": {
    "local_path": "resources/seed.glb",
    "vm_path": "/home/user/Documents/seed.glb",
    "format": "glb"
  },
  "light_setup_spec": {
    "files_to_place": [
      {
        "resource_path": "resources/seed.glb",
        "path": "/home/user/Documents/seed.glb"
      }
    ],
    "pre_launch": [
      {
        "type": "prepare_glb",
        "source_path": "/home/user/Documents/seed.glb",
        "prepared_blend_path": "/home/user/Documents/seed_prepared.blend"
      }
    ],
    "app_launch": {
      "command": ["blender", "/home/user/Documents/seed_prepared.blend"],
      "window_title": "seed_prepared.blend"
    }
  },
  "evaluator": {
    "kind": "python_verifier",
    "entrypoint": "verify"
  },
  "verifier_code": "import os\\n\\ndef verify(result, expected, **kwargs) -> float:\\n    # check the saved .blend in `result` when the task depends on Blender-internal state\\n    # check expected.get(\\\"export_vm_path\\\", \\\"\\\") only when export is an additional deliverable\\n    return 0.0",
  "task_guidance": "optional short guidance",
  "result_vm_path": "/home/user/Documents/result.blend",
  "expected": {
    "type": "rule",
    "rules": {},
    "export_vm_path": "/home/user/Documents/result.glb"
  },
  "snapshot": "desktop",
  "source": "file_based_synthesis",
  "related_apps": ["blender"]
}
```
"""

# ---------------------------------------------------------------------------
# Blender tool semantic tokens
# ---------------------------------------------------------------------------

BLENDER_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    # ── GUI-only tools (no CLI equivalent) ──
    "rename_outliner_object": ("rename", "name"),
    "set_object_shading_mode": ("shade smooth", "shade flat", "shading"),

    # ── GUI tools that MAY survive dedup (visual-dependent) ──
    "duplicate_and_move_object": ("duplicate", "copy", "move", "x-axis"),
    "duplicate_object_and_place": ("duplicate", "copy", "place", "move"),

    # ── CLI tools (from registry) ──
    "object_add": ("add", "primitive", "cube", "sphere", "cylinder"),
    "object_remove": ("remove", "delete"),
    "object_duplicate": ("duplicate", "copy"),
    "object_transform": ("location", "rotation", "scale", "transform", "translate"),
    "object_set": ("rename", "name", "visible", "location", "rotation", "scale"),
    "object_list": ("list", "objects", "scene"),
    "material_create": ("material", "color", "metallic", "roughness"),
    "material_assign": ("material", "assign"),
    "material_set": ("material", "color", "metallic", "roughness"),
    "modifier_add": ("modifier", "subdivision", "bevel", "boolean"),
    "modifier_set": ("modifier", "parameter"),
    "export_gltf": ("export", ".glb", ".gltf", "glb", "gltf"),
    "export_obj": ("export", ".obj", "obj"),
    "animation_keyframe": ("keyframe", "animation", "frame"),
    "animation_frame_range": ("frame range", "start", "end"),
    "camera_add": ("camera", "focal"),
    "light_add": ("light", "point", "sun", "spot"),
    "render_settings": ("render", "resolution", "samples", "engine"),

    # ── Legacy GUI names (for backward compat with existing task packages) ──
    "set_material_base_color": ("material", "color", "base color"),
    "create_new_material": ("material", "new material"),
    "export_scene_to_obj": ("export", ".obj", "obj"),
    "export_scene_to_gltf": ("export", ".glb", ".gltf", "glb", "gltf"),
    "set_object_transform_value": ("location", "rotation", "scale", "transform"),
    "apply_all_transforms": ("apply transforms", "location", "rotation", "scale", "transform"),
}

BLENDER_TRANSIENT_UI_TOKENS = (
    "local_view_active",
    "active_workspace",
    "selected_object",
    "workspace ==",
    "cube selected",
    "local view active",
    "shading workspace active",
)


# ---------------------------------------------------------------------------
# BlenderAdapter class
# ---------------------------------------------------------------------------

@register_adapter
class BlenderAdapter(AppAdapter):
    """Adapter for Blender 3D (.glb, .blend files)."""

    name = "blender"
    supported_formats = ["glb", "blend"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{seed.seed_id}.json"

        if seed.format.lower() == "glb":
            meta = _summarize_glb_document(_read_glb_json_document(seed.local_path))
            output_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            return meta

        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tmp:
            tmp.write(_build_local_introspection_script(seed.local_path, str(output_path), seed.format))
            script_path = tmp.name

        try:
            result = subprocess.run(
                ["blender", "--background", "--python", script_path],
                check=True,
                capture_output=True,
                text=True,
                timeout=180,
            )
        finally:
            Path(script_path).unlink(missing_ok=True)

        if not output_path.exists():
            raise RuntimeError(
                "Blender introspection produced no metadata file. "
                f"stdout_tail={result.stdout[-1000:]} stderr_tail={result.stderr[-1000:]}"
            )
        return json.loads(output_path.read_text(encoding="utf-8"))

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        source_name = Path(seed.local_path).name
        stem = Path(source_name).stem
        source_vm_path = f"/home/user/Documents/{source_name}"
        prepared_blend_vm_path = f"/home/user/Documents/{stem}_prepared.blend"
        launch_vm_path = prepared_blend_vm_path if seed.format.lower() == "glb" else source_vm_path
        return {
            "source_vm_path": source_vm_path,
            "prepared_blend_vm_path": prepared_blend_vm_path,
            "launch_vm_path": launch_vm_path,
        }

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        ok = vm.upload_file(seed.local_path, paths["source_vm_path"])
        if not ok:
            raise RuntimeError(f"Failed to upload seed to VM: {seed.local_path}")
        if seed.format.lower() == "glb":
            original_timeout = vm.timeout
            vm.timeout = max(original_timeout, 120)
            try:
                prep = vm.shell(
                    _build_prepare_glb_shell(paths["source_vm_path"], paths["prepared_blend_vm_path"]),
                    wait=1.0,
                )
            finally:
                vm.timeout = original_timeout
            if not prep["ok"]:
                raise RuntimeError(f"Failed to prepare GLB on VM: {prep['stderr'] or prep['stdout']}")
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        target = vm_paths["launch_vm_path"]
        script_path = "/tmp/_file_based_capture_focus.py"
        script = _build_capture_focus_script()
        return (
            f"cat > {script_path} <<'PY'\n"
            f"{script}"
            "PY\n"
            f"DISPLAY=:0 blender {target} --python {script_path} > /tmp/blender_file_based.log 2>&1 &"
        )

    def build_kill_cmd(self) -> str:
        return "pkill -f blender || true"

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        return (
            f"Explore this Blender seed file: {seed.seed_id}. "
            f"Current VM asset path: {vm_paths['launch_vm_path']}. "
            "Focus on visible object structure, materials, modifiers, collections, "
            "and editing opportunities that can become verifiable GUI tasks. "
            "The launch flow already recenters the main mesh and switches the viewport "
            "to a more informative shading mode, so use the whole asset rather than a tiny local patch. "
            "If a workspace switch changes the viewport, recover one globally framed view of the full asset "
            "before drilling into local shader or panel details."
        )

    def get_app_description(self) -> str:
        return (
            "Blender — a free and open-source 3D creation suite. "
            "Key features: 3D modeling, importing external assets, object transforms, "
            "material editing, viewport inspection, file export, and scene organization. "
            "Main UI areas: 3D Viewport, Outliner, Properties editor, Timeline, header menus. "
            "Notable interactions: Outliner selection, G/R/S transforms, material editing in "
            "Properties, save/export via File menu, framing selected objects in viewport."
        )

    def get_app_launch_wait(self) -> float:
        return 10.0

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        from task_weave.synthesis.explore.goals import DEFAULT_GOAL_ORDER
        return list(DEFAULT_GOAL_ORDER)

    def get_synthesis_prompt(self) -> str:
        return BLENDER_SYNTHESIS_PROMPT

    def get_cli_registry(self) -> list[dict[str, Any]]:
        from task_weave.synthesis.cli_tools import load_cli_registry
        return load_cli_registry()

    def get_gui_whitelist(self) -> list[dict[str, Any]]:
        """GUI tools that must survive dedup — distinct from any CLI tool."""
        return [
            {
                "name": "apply_object_transform",
                "match": ["apply", "transform"],
                "description": "Apply all transforms (Ctrl+A) — resets location/rotation/scale to identity while preserving geometry",
                "procedure": (
                    "1. Click the target object in the 3D viewport to select it (orange outline confirms selection)\n"
                    "2. Press Ctrl+A — the 'Apply' menu appears\n"
                    "3. Click 'All Transforms' in the menu\n"
                    "Result: Location resets to (0,0,0), Rotation to (0,0,0), Scale to (1,1,1) in the Properties panel"
                ),
            },
            {
                "name": "move_object_to_collection",
                "match": ["move", "collection"],
                "description": "Move the selected object to a new or existing collection for scene organization",
                "procedure": (
                    "1. Click the target object in the 3D viewport to select it\n"
                    "2. Press M — the 'Move to Collection' dialog appears\n"
                    "3. Either: click an existing collection name, OR click 'New Collection', type the name, press Enter\n"
                    "4. Click 'OK' to confirm the move\n"
                    "Result: Object appears under the chosen collection in the Outliner"
                ),
            },
            {
                "name": "set_viewport_shading_mode",
                "match": ["viewport", "shading", "mode"],
                "description": "Switch viewport shading between Solid, Material Preview, Rendered, and Wireframe modes",
                "procedure": (
                    "1. Move the mouse cursor over the 3D viewport area\n"
                    "2. Press Z — the Shading pie menu appears at the cursor\n"
                    "3. Move the mouse toward the desired mode and release:\n"
                    "   - UP: Rendered\n"
                    "   - RIGHT: Material Preview\n"
                    "   - DOWN: Wireframe\n"
                    "   - LEFT: Solid\n"
                    "Alternative: Click the shading icons in the header bar at the top-right of the 3D viewport "
                    "(4 sphere icons — from left to right: Wireframe, Solid, Material Preview, Rendered)"
                ),
            },
            {
                "name": "configure_and_render_scene",
                "match": ["render", "scene", "configure"],
                "description": "Configure render settings and trigger a final render (F12), then save the rendered image to a file",
                "procedure": (
                    "1. Press F12 to start rendering — the 3D viewport area is REPLACED by a Render Result editor\n"
                    "2. Wait for rendering to complete (the progress bar/percentage at the top of the render area disappears)\n"
                    "3. IMPORTANT: After render completes, look at the TOP-LEFT corner of the render area. "
                    "You will see a menu bar with 'Image' as the first menu item (it looks like a small header row "
                    "with text 'Image', 'View', etc. at the very top of the rendered image area, approximately y=75 in the header strip)\n"
                    "4. Click 'Image' in that header → a dropdown appears → click 'Save As...'\n"
                    "5. A file browser opens. In the file browser:\n"
                    "   a. Look at the top path bar — click it and type the full directory path (e.g. /home/user/Documents/)\n"
                    "   b. At the bottom of the file browser, find the filename text field — click it, clear it, type the output filename\n"
                    "   c. Click the 'Save As Image' button at the bottom-right corner\n"
                    "Note: If no camera exists, F12 will show an error. Add a camera first via CLI."
                ),
            },
            {
                "name": "enter_edit_mode",
                "match": ["edit", "mode"],
                "description": "Switch the selected object from Object Mode to Edit Mode for mesh editing",
                "procedure": (
                    "1. Click the target mesh object in the 3D viewport to select it\n"
                    "2. Press Tab to toggle into Edit Mode\n"
                    "Result: The mode indicator in the top-left of the viewport header changes to 'Edit Mode', "
                    "and the mesh vertices/edges/faces become visible and selectable"
                ),
            },
            {
                "name": "frame_selected_object",
                "match": ["frame", "selected"],
                "description": "Frame the selected object in the 3D viewport (Numpad .) to center and zoom on it",
                "procedure": (
                    "1. Click the target object in the 3D viewport to select it\n"
                    "2. Move the mouse cursor over the 3D viewport\n"
                    "3. Press Numpad . (period on the numpad)\n"
                    "Alternative if no numpad: use menu View > Frame Selected\n"
                    "Result: The viewport pans and zooms to center the selected object"
                ),
            },
            {
                "name": "toggle_local_view",
                "match": ["local", "view", "isolate"],
                "description": "Toggle Local View (/ key) to isolate the selected object for detailed inspection",
                "procedure": (
                    "1. Click the target object in the 3D viewport to select it\n"
                    "2. Move the mouse cursor over the 3D viewport\n"
                    "3. Press Numpad / (slash on the numpad)\n"
                    "Result: Only the selected object is visible; all others are hidden. "
                    "The header shows '(Local)' to indicate Local View is active. Press Numpad / again to exit."
                ),
            },
            {
                "name": "switch_to_shading_workspace",
                "match": ["shading", "workspace"],
                "description": "Switch to the Shading workspace to access shader editor and material node editing",
                "procedure": (
                    "1. Look at the workspace tabs at the very top of the Blender window "
                    "(Layout, Modeling, Sculpting, UV Editing, Texture Paint, Shading, Animation, Rendering, Compositing...)\n"
                    "2. Click the 'Shading' tab\n"
                    "Result: The workspace switches to show a 3D viewport on top and the Shader Editor on the bottom, "
                    "with the viewport in Material Preview mode"
                ),
            },
        ]

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **CLI↔GUI sync for Blender:**\n"
            "  CLI tools run `blender --background` in a separate process and save\n"
            "  changes to the .blend file on disk. The open GUI session does NOT\n"
            "  auto-refresh. After CLI edits, use **File > Revert** (or the CLI\n"
            "  `revert` command) in the GUI to reload the updated file."
        )

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return BLENDER_TOOL_SEMANTIC_TOKENS

    def enrich_task_guidance(self, guidance: dict[str, Any], seed: SeedRecord) -> dict[str, Any]:
        # Blender-specific guidance enrichment is done in task_package_synthesis.py
        # via _enrich_task_guidance(). We keep it there for now.
        return guidance

    def get_procedural_tokens(self) -> tuple[str, ...]:
        return (
            "click ",
            "press ",
            "select ",
            "open ",
            "switch ",
            "right-click",
            "double-click",
        )

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        return BLENDER_TRANSIENT_UI_TOKENS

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
        guidance = str(pkg.get("task_guidance", "") or "").lower()
        verifier_code = str(pkg.get("verifier_code", "") or "").lower()
        contract_text = f"{instruction}\n{guidance}"
        if "export" in instruction and isinstance(result_vm_path, str) and result_vm_path.endswith(".blend"):
            if not expected_export_path:
                errors.append("export tasks with .blend result_vm_path must declare expected.export_vm_path for the exported artifact")

        export_suffixes = (".glb", ".gltf", ".obj")
        is_export_artifact_result = isinstance(result_vm_path, str) and result_vm_path.lower().endswith(export_suffixes)
        internal_state_request_tokens = (
            "collection",
            "modifier",
            "render settings",
            "cycles",
            "eevee",
            "samples",
            "frame range",
            "keyframe",
            "timeline",
            "animation",
        )
        requests_internal_state = any(token in contract_text for token in internal_state_request_tokens)
        internal_state_tokens = (
            "collection membership",
            "bpy.data.collections",
            "users_collection",
            " modifier",
            ".modifiers",
            "modifier stack",
            "scene.render",
            "render settings",
            "bpy.data.actions",
            "animation_data",
            "keyframe",
            "frame_start",
            "frame_end",
        )
        mentions_internal_state = any(token in verifier_code for token in internal_state_tokens)
        if is_export_artifact_result and requests_internal_state:
            errors.append(
                "instruction/task_guidance requests Blender-internal scene state but result_vm_path points to an exported artifact; "
                "use a .blend result_vm_path and expected.export_vm_path for edit-plus-export tasks"
            )
        if is_export_artifact_result and mentions_internal_state:
            errors.append(
                "verifier_code checks Blender-internal state while result_vm_path points to an exported artifact; "
                "use a .blend result_vm_path and expected.export_vm_path for export tasks that depend on internal scene state"
            )
        return errors

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        source_name = Path(paths["source_vm_path"]).name
        launch_name = Path(paths["launch_vm_path"]).name
        spec: dict[str, Any] = {
            "files_to_place": [
                {
                    "resource_path": f"resources/{Path(seed.local_path).name}",
                    "path": paths["source_vm_path"],
                }
            ],
            "app_launch": {
                "command": ["blender", paths["launch_vm_path"]],
                "window_title": launch_name,
            },
        }
        if seed.format.lower() == "glb":
            spec["pre_launch"] = [
                {
                    "type": "prepare_glb",
                    "source_path": paths["source_vm_path"],
                    "prepared_blend_path": paths["prepared_blend_vm_path"],
                    "window_title": source_name,
                }
            ]
        return spec

    def get_bpy_reference(self) -> str:
        """Load the bpy API quick reference for CLI planning."""
        ref_path = Path(__file__).resolve().parent.parent.parent / "tool_definitions" / "blender-bpy-reference.md"
        if ref_path.exists():
            return ref_path.read_text(encoding="utf-8")
        return ""

    def get_setup_review_prompt(self) -> str:
        """Blender-specific setup review prompt."""
        return """\
You are a quality reviewer for Blender automation benchmark tasks.

You are looking at a Blender window that has just been set up with a seed file.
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

Blend file path: {seed_file}

Available CLI Tools (formal task interface):
{cli_tools}

{bpy_reference_section}

Check these aspects:
1. TARGET VISIBILITY: Are objects/materials/collections mentioned in the instruction
   actually visible or reachable in the current Outliner/Properties/Viewport?
2. OPERATION FEASIBILITY: Can the described operations (menu paths, panels, shortcuts)
   be performed from the current workspace/mode state?
3. NAMING ACCURACY: Do the names in the instruction match what's actually shown in the UI?
4. SPECIFICITY: Is the instruction specific enough for an agent to execute unambiguously?
5. VERIFIER LOGIC: Does the verifier check properties consistent with what the instruction asks?
6. CLI FEASIBILITY: If the task guidance contains project CLI tool commands such as
   `object_set ...`, `material_create ...`, or `export_gltf ...`, treat those aliases as
   the official supported task interface. Check whether the referenced object/material names,
   parameters, and output paths are correct for this seed and whether the command matches an
   available CLI tool usage pattern.

Important guidance-review rule:
- Do NOT rewrite valid project CLI aliases into raw `bpy` code or full
  `blender -b --python-expr ...` commands just because they are not standard Blender shell
  commands. Alias CLI commands listed in Available CLI Tools are valid and preferred as
  agent-facing guidance.
- Only suggest revising CLI guidance when the alias itself is wrong for this task
  (wrong tool name, wrong params, wrong target object/material/path, unsupported command,
  or missing critical step).

A screenshot of the current Blender state is provided with each message — you always
see the latest screen. You have up to 8 actions. Available action types:
- shell: Run a shell command. You can use `blender -b {seed_file} --python-expr "import bpy; \
..."` to precisely inspect scene contents (object names, materials, transforms, etc.) — \
this is more reliable than reading the GUI screenshot. You can also run read-only commands \
like ls, cat, wmctrl -l.
- gui: Perform a GUI action to explore (e.g., click Outliner to expand, switch workspace)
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

    def _default_app_launch_command(self, paths: dict[str, str]) -> list[str]:
        return ["blender", paths["launch_vm_path"]]
