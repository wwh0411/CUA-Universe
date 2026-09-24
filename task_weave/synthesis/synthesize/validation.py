"""Validation helpers for file-based synthesis schemas."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


_PROCEDURAL_TOKENS = (
    "click ",
    "press ",
    "select ",
    "open ",
    "switch ",
    "right-click",
    "double-click",
)

_SEMANTIC_RESULT_TOKENS = (
    "rename",
    "change",
    "set ",
    "duplicate",
    "move ",
    "export",
    "adjust",
    "apply ",
    "create",
    "delete",
    "hide",
    "show",
    "toggle visibility",
)


def _looks_procedural_instruction(text: str) -> bool:
    lowered = (text or "").strip().lower()
    if not lowered:
        return False
    procedural_hits = sum(token in lowered for token in _PROCEDURAL_TOKENS)
    semantic_hits = sum(token in lowered for token in _SEMANTIC_RESULT_TOKENS)
    return procedural_hits >= 2 and semantic_hits <= 1


def _verifier_relies_on_transient_ui_state(verifier_code: str) -> bool:
    lowered = (verifier_code or "").lower()
    transient_tokens = (
        "local_view_active",
        "active_workspace",
        "selected_object",
        "workspace ==",
        "cube selected",
        "local view active",
        "shading workspace active",
    )
    semantic_tokens = (
        "material",
        "base_color",
        "roughness",
        "metallic",
        "location",
        "rotation",
        "scale",
        "duplicate",
        "vertex",
        "vertices",
        "object_names",
        "mesh_count",
        "export",
        "obj",
        "glb",
        "gltf",
        "name ==",
        "name !=",
    )
    has_transient = any(token in lowered for token in transient_tokens)
    has_semantic = any(token in lowered for token in semantic_tokens)
    return has_transient and not has_semantic


def _expect_type(data: dict[str, Any], key: str, expected: type, errors: list[str]) -> Any:
    value = data.get(key)
    if not isinstance(value, expected):
        errors.append(f"{key} must be {expected.__name__}")
        return None
    return value


def validate_seed_manifest_entry(entry: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(entry, dict):
        return ["entry must be an object"]

    seed_id = _expect_type(entry, "seed_id", str, errors)
    local_path = _expect_type(entry, "local_path", str, errors)
    fmt = _expect_type(entry, "format", str, errors)
    file_size = entry.get("file_size")
    if file_size is not None and not isinstance(file_size, int):
        errors.append("file_size must be int")
    if seed_id is not None and not seed_id.strip():
        errors.append("seed_id must be non-empty")
    if local_path is not None and not local_path.startswith("/"):
        errors.append("local_path must be an absolute path")
    if fmt is not None and not fmt.strip():
        errors.append("format must be non-empty")
    return errors


def validate_light_setup_spec(spec: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(spec, dict):
        return ["light_setup_spec must be an object"]

    files = spec.get("files_to_place")
    if not isinstance(files, list) or not files:
        errors.append("files_to_place must be a non-empty list")
    else:
        for idx, item in enumerate(files):
            if not isinstance(item, dict):
                errors.append(f"files_to_place[{idx}] must be an object")
                continue
            resource_path = item.get("resource_path")
            vm_path = item.get("path")
            if not isinstance(resource_path, str) or not resource_path:
                errors.append(f"files_to_place[{idx}].resource_path must be non-empty str")
            if not isinstance(vm_path, str) or not vm_path.startswith("/"):
                errors.append(f"files_to_place[{idx}].path must be an absolute path")

    app_launch = spec.get("app_launch")
    if not isinstance(app_launch, dict):
        errors.append("app_launch must be an object")
    else:
        command = app_launch.get("command")
        title = app_launch.get("window_title")
        if not isinstance(command, (str, list)) or not command:
            errors.append("app_launch.command must be a non-empty string or argv list")
        if not isinstance(title, str) or not title.strip():
            errors.append("app_launch.window_title must be a non-empty string")

    pre_launch = spec.get("pre_launch")
    if pre_launch is not None:
        if not isinstance(pre_launch, list):
            errors.append("pre_launch must be a list when provided")
        else:
            for idx, item in enumerate(pre_launch):
                if not isinstance(item, dict):
                    errors.append(f"pre_launch[{idx}] must be an object")
                    continue
                step_type = item.get("type")
                if not isinstance(step_type, str) or not step_type.strip():
                    errors.append(f"pre_launch[{idx}].type must be a non-empty string")
                if step_type == "prepare_glb":
                    source_path = item.get("source_path")
                    prepared_blend_path = item.get("prepared_blend_path")
                    if not isinstance(source_path, str) or not source_path.startswith("/"):
                        errors.append(f"pre_launch[{idx}].source_path must be an absolute path")
                    if not isinstance(prepared_blend_path, str) or not prepared_blend_path.startswith("/"):
                        errors.append(f"pre_launch[{idx}].prepared_blend_path must be an absolute path")

    return errors


def validate_task_package(task_package: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(task_package, dict):
        return ["task_package must be an object"]

    instruction_text = ""
    for key in ("instruction", "seed_id", "verifier_code"):
        value = task_package.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{key} must be a non-empty string")
        elif key == "instruction":
            instruction_text = value.lower()
    verifier_code = task_package.get("verifier_code", "")
    if instruction_text and _looks_procedural_instruction(instruction_text):
        errors.append("instruction should describe the desired end state, not a click-by-click UI procedure")

    seed_resource = task_package.get("seed_resource")
    if not isinstance(seed_resource, dict):
        errors.append("seed_resource must be an object")
    else:
        local_path = seed_resource.get("local_path")
        vm_path = seed_resource.get("vm_path")
        fmt = seed_resource.get("format")
        if not isinstance(local_path, str) or not local_path:
            errors.append("seed_resource.local_path must be non-empty str")
        if not isinstance(vm_path, str) or not vm_path.startswith("/"):
            errors.append("seed_resource.vm_path must be an absolute path")
        if not isinstance(fmt, str) or not fmt.strip():
            errors.append("seed_resource.format must be non-empty str")

    evaluator = task_package.get("evaluator")
    if not isinstance(evaluator, dict):
        errors.append("evaluator must be an object")
    else:
        kind = evaluator.get("kind")
        entrypoint = evaluator.get("entrypoint")
        if not isinstance(kind, str) or not kind.strip():
            errors.append("evaluator.kind must be a non-empty string")
        if not isinstance(entrypoint, str) or not entrypoint.strip():
            errors.append("evaluator.entrypoint must be a non-empty string")

    setup_errors = validate_light_setup_spec(task_package.get("light_setup_spec"))
    errors.extend(f"light_setup_spec.{msg}" for msg in setup_errors)

    snapshot = task_package.get("snapshot")
    if snapshot is not None and (not isinstance(snapshot, str) or not snapshot.strip()):
        errors.append("snapshot must be a non-empty string when provided")

    source = task_package.get("source")
    if source is not None and not isinstance(source, str):
        errors.append("source must be a string when provided")

    related_apps = task_package.get("related_apps")
    if related_apps is not None:
        if not isinstance(related_apps, list) or not all(isinstance(item, str) for item in related_apps):
            errors.append("related_apps must be a list[str] when provided")

    expected = task_package.get("expected")
    expected_export_path = ""
    if isinstance(expected, dict):
        export_value = expected.get("export_vm_path")
        if isinstance(export_value, str):
            expected_export_path = export_value

    result_vm_path = task_package.get("result_vm_path")
    if result_vm_path is not None and (not isinstance(result_vm_path, str) or not result_vm_path.startswith("/")):
        errors.append("result_vm_path must be an absolute path when provided")
    elif isinstance(result_vm_path, str):
        if "export" in instruction_text and result_vm_path.endswith(".blend"):
            errors.append("export tasks should set result_vm_path to the exported file, not the prepared .blend scene")
        instruction_mentions_result = (
            result_vm_path.lower() in instruction_text
            or Path(result_vm_path).name.lower() in instruction_text
        )
        instruction_mentions_expected_export = (
            bool(expected_export_path)
            and (
                expected_export_path.lower() in instruction_text
                or Path(expected_export_path).name.lower() in instruction_text
            )
        )
        if "export" in instruction_text and not (instruction_mentions_result or instruction_mentions_expected_export):
            errors.append("export tasks should mention the exported filename or path in the instruction")
        if "export" not in instruction_text:
            seed_launch_vm_path = ""
            if isinstance(seed_resource, dict):
                launch_value = seed_resource.get("launch_vm_path")
                if isinstance(launch_value, str):
                    seed_launch_vm_path = launch_value
            guidance_text = str(task_package.get("task_guidance", "") or "").lower()
            result_name = Path(result_vm_path).name.lower()
            mentions_result_anywhere = (
                result_vm_path.lower() in instruction_text
                or result_name in instruction_text
                or result_vm_path.lower() in guidance_text
                or result_name in guidance_text
            )
            if (
                seed_launch_vm_path
                and result_vm_path != seed_launch_vm_path
                and not mentions_result_anywhere
            ):
                errors.append(
                    "non-export tasks that verify a different .blend path must explicitly mention that saved filename/path in instruction or task_guidance"
                )

    if isinstance(verifier_code, str):
        hardcoded_paths = sorted(set(re.findall(r"/home/user/Documents/[A-Za-z0-9._/\\-]+", verifier_code)))
        uses_result_arg = "result" in verifier_code
        if not uses_result_arg and not hardcoded_paths:
            errors.append("verifier_code should either reference the result argument or use a consistent explicit result path")
        if isinstance(result_vm_path, str) and result_vm_path.startswith("/"):
            if hardcoded_paths:
                mismatches = [path for path in hardcoded_paths if path != result_vm_path]
                if mismatches:
                    errors.append(
                        "verifier_code hardcoded path(s) must match result_vm_path: "
                        + ", ".join(mismatches)
                    )
        if _verifier_relies_on_transient_ui_state(verifier_code):
            errors.append("verifier_code should not rely only on transient UI state such as selection, workspace, or local view")

    # Check: instruction says "create new file" but result_vm_path points to seed
    if instruction_text and isinstance(result_vm_path, str):
        creates_new = bool(re.search(
            r"create\s+(?:a\s+)?(?:new\s+)?(?:draw\.?io\s+)?(?:file|diagram)",
            instruction_text,
        ))
        if creates_new and isinstance(seed_resource, dict):
            seed_vm_path = seed_resource.get("vm_path", "")
            if isinstance(seed_vm_path, str) and result_vm_path == seed_vm_path:
                errors.append(
                    "instruction asks to create a new file but result_vm_path still points to the seed file; "
                    "the task contradicts itself"
                )

    return errors


def summarize_manifest(manifest_path: str | Path) -> dict[str, Any]:
    path = Path(manifest_path)
    return {
        "manifest_path": str(path),
        "exists": path.exists(),
        "size_bytes": path.stat().st_size if path.exists() else 0,
    }
