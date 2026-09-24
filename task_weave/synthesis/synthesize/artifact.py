"""Artifact writer for file-based task packages."""

from __future__ import annotations

import json
import re
import shlex
import shutil
import textwrap
from pathlib import Path
from typing import Any

from task_weave.synthesis.explore.introspection import (
    build_light_setup_spec,
    build_prepare_glb_shell,
    build_seed_resource_spec,
    default_vm_seed_paths,
)
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.seed_manifest import SeedRecord
from task_weave.synthesis.synthesize.validation import validate_task_package


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower().strip())[:60].strip("_")
    return slug or "file_based_task"


def _rewrite_resource_paths(task_package: dict[str, Any], resource_filename: str) -> dict[str, Any]:
    pkg = json.loads(json.dumps(task_package))
    resource_rel = f"resources/{resource_filename}"

    seed_resource = pkg.get("seed_resource", {})
    if isinstance(seed_resource, dict):
        seed_resource["local_path"] = resource_rel

    setup = pkg.get("light_setup_spec", {})
    for item in setup.get("files_to_place", []) if isinstance(setup, dict) else []:
        if isinstance(item, dict):
            item["resource_path"] = resource_rel
    return pkg


def _command_to_shell(command: Any) -> str:
    if isinstance(command, list):
        return " ".join(shlex.quote(str(part)) for part in command)
    return str(command)


def _make_eval_py(task_id: str, entrypoint: str, result: dict[str, Any], expected: dict[str, Any], options: dict[str, Any]) -> str:
    remote_base = f"/home/user/tasks/{task_id}"
    result_path = result.get("path", "")
    expected_json = json.dumps(expected, ensure_ascii=False)
    options_json = json.dumps(options, ensure_ascii=False)
    return textwrap.dedent(
        f"""\
        #!/usr/bin/env python3
        import importlib.util
        import traceback

        RESULT_PATH = {result_path!r}
        EXPECTED = {expected_json}
        OPTIONS = {options_json}

        spec = importlib.util.spec_from_file_location(
            "verifier", "{remote_base}/verifier.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        try:
            outcome = getattr(mod, "{entrypoint}")(RESULT_PATH, EXPECTED, **OPTIONS)
            if isinstance(outcome, dict):
                passed = bool(outcome.get("passed"))
            elif isinstance(outcome, (int, float)):
                passed = float(outcome) >= 1.0
            else:
                passed = bool(outcome)
        except Exception:
            traceback.print_exc()
            passed = False

        print("OK" if passed else "FAIL")
        """
    )


def _build_pre_launch_config(pre_launch: list[dict[str, Any]]) -> list[dict[str, Any]]:
    config: list[dict[str, Any]] = []
    for item in pre_launch:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "prepare_glb":
            source_path = str(item.get("source_path", ""))
            prepared_blend_path = str(item.get("prepared_blend_path", ""))
            if not source_path or not prepared_blend_path:
                continue
            shell = build_prepare_glb_shell(source_path, prepared_blend_path)
            config.append({
                "type": "execute",
                "parameters": {
                    "command": ["bash", "-c", shell],
                },
            })
    return config


def build_osworld_task_json(
    task_package: dict[str, Any],
    task_dir: Path,
    *,
    task_id: str,
    remote_task_dir: str,
    snapshot_name: str = "desktop",
    source: str = "file_based_synthesis",
    related_apps: list[str] | None = None,
) -> dict[str, Any]:
    pkg = dict(task_package)
    seed_resource = pkg.get("seed_resource", {})
    setup = pkg.get("light_setup_spec", {})
    evaluator = pkg.get("evaluator", {})

    config_files: list[dict[str, str]] = []
    for item in setup.get("files_to_place", []):
        resource_path = item.get("resource_path", "")
        vm_path = item.get("path", "")
        local_path = str((task_dir / resource_path).resolve())
        config_files.append({
            "local_path": local_path,
            "path": vm_path,
        })

    result_vm_path = pkg.get("result_vm_path") or seed_resource.get("launch_vm_path") or seed_resource.get("vm_path", "")
    result = pkg.get("result") or {
        "type": "vm_file",
        "path": result_vm_path,
        "dest": Path(result_vm_path).name if result_vm_path else "result.bin",
    }
    expected = pkg.get("expected") or {"type": "rule", "rules": {}}
    evaluator_options = pkg.get("evaluator_options", {})
    entrypoint = evaluator.get("entrypoint", "verify")

    remote_verifier = f"{remote_task_dir}/verifier.py"
    remote_eval = f"{remote_task_dir}/eval.py"
    extra_uploads = [
        {
            "local_path": str((task_dir / "verifier.py").resolve()),
            "path": remote_verifier,
        },
        {
            "local_path": str((task_dir / "eval.py").resolve()),
            "path": remote_eval,
        },
    ]

    config: list[dict[str, Any]] = []
    if config_files or extra_uploads:
        config.append({
            "type": "upload_file",
            "parameters": {
                "files": config_files + extra_uploads,
            },
        })
    config.extend(_build_pre_launch_config(setup.get("pre_launch", [])))

    launch = setup.get("app_launch", {})
    launch_command = launch.get("command")
    if launch_command:
        launch_shell = _command_to_shell(launch_command)
        if "DISPLAY=" not in launch_shell:
            launch_shell = f"DISPLAY=:0 {launch_shell}"
        config.append({
            "type": "execute",
            "parameters": {
                "command": [
                    "bash",
                    "-c",
                    f"{launch_shell} > /tmp/file_based_app.log 2>&1 &",
                ]
            },
        })
        config.append({
            "type": "sleep",
            "parameters": {
                "seconds": int(pkg.get("launch_wait_seconds", 10)),
            },
        })

    return {
        "id": task_id,
        "snapshot": pkg.get("snapshot", snapshot_name),
        "instruction": pkg.get("instruction", ""),
        "source": pkg.get("source", source),
        "config": config,
        "trajectory": pkg.get("trajectory", f"trajectories/{task_id}"),
        "related_apps": pkg.get("related_apps", related_apps or ["blender"]),
        "evaluator": {
            "postconfig": pkg.get("evaluator_postconfig", [
                {
                    "type": "activate_window",
                    "parameters": {
                        "window_name": launch.get("window_title", ""),
                        "strict": False,
                    },
                },
                {
                    "type": "sleep",
                    "parameters": {
                        "seconds": 0.5,
                    },
                },
                {
                    "type": "execute",
                    "parameters": {
                        "command": [
                            "python",
                            "-c",
                            "import pyautogui; pyautogui.hotkey('ctrl', 's')",
                        ],
                    },
                },
                {
                    "type": "sleep",
                    "parameters": {
                        "seconds": 1.0,
                    },
                },
            ]),
            "func": "exact_match",
            "expected": {"type": "rule", "rules": {"expected": "OK\n"}},
            "result": {
                "type": "vm_command_line",
                "command": f"python3 {remote_eval}",
                "shell": True,
            },
            "options": {},
        },
        "proxy": False,
        "fixed_ip": False,
        "possibility_of_env_change": "low",
        "task_guidance": pkg.get("task_guidance", ""),
    }


def materialize_task_package(
    task_package: dict[str, Any],
    seed: SeedRecord,
    output_dir: str | Path,
    *,
    task_slug: str | None = None,
    adapter: AppAdapter | None = None,
) -> Path:
    """Write a task package and copy the referenced seed resource into place."""
    if not seed.exists():
        raise FileNotFoundError(f"Seed file not found: {seed.local_path}")

    slug = task_slug or _slugify(task_package.get("instruction", ""))
    task_dir = Path(output_dir) / slug
    resources_dir = task_dir / "resources"
    resources_dir.mkdir(parents=True, exist_ok=True)

    source_path = Path(seed.local_path)
    copied_name = source_path.name
    copied_path = resources_dir / copied_name
    shutil.copy2(source_path, copied_path)

    pkg = _rewrite_resource_paths(task_package, copied_name)
    vm_paths = default_vm_seed_paths(seed, adapter=adapter)
    task_id = pkg.get("id") or slug
    remote_task_dir = f"/home/user/tasks/{task_id}"
    pkg["seed_id"] = seed.seed_id
    pkg["seed_resource"] = build_seed_resource_spec(seed, adapter=adapter)
    pkg["light_setup_spec"] = build_light_setup_spec(seed, adapter=adapter)
    result_vm_path = pkg.get("result_vm_path")
    if not isinstance(result_vm_path, str) or not result_vm_path.startswith("/"):
        pkg["result_vm_path"] = vm_paths["launch_vm_path"]

    evaluator = pkg.get("evaluator", {})
    result = pkg.get("result") or {
        "type": "vm_file",
        "path": pkg["result_vm_path"],
        "dest": Path(pkg["result_vm_path"]).name,
    }
    expected = pkg.get("expected") or {"type": "rule", "rules": {}}
    eval_py = _make_eval_py(
        task_id,
        evaluator.get("entrypoint", "verify"),
        result,
        expected,
        pkg.get("evaluator_options", {}),
    )

    verifier_code = pkg.get("verifier_code", "")
    if isinstance(verifier_code, list):
        verifier_code = "\n".join(str(item) for item in verifier_code)
    elif not isinstance(verifier_code, str):
        verifier_code = (
            "# Non-string verifier_code was normalized during materialization.\n"
            "def verify(result=None, expected=None, **kwargs):\n"
            "    return 0.0\n"
        )
    pkg["verifier_code"] = verifier_code
    (task_dir / "verifier.py").write_text(verifier_code, encoding="utf-8")
    (task_dir / "eval.py").write_text(eval_py, encoding="utf-8")
    task_json = build_osworld_task_json(
        pkg,
        task_dir,
        task_id=task_id,
        remote_task_dir=remote_task_dir,
    )

    (task_dir / "task_package.json").write_text(
        json.dumps(pkg, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (task_dir / "task.json").write_text(
        json.dumps(task_json, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (task_dir / "seed_manifest_entry.json").write_text(
        json.dumps(seed.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return task_dir
