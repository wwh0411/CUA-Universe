"""Task prompt augmentation helpers for OSWorld examples."""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Tuple


GUEST_PATH_RE = re.compile(r"/home/user/[^\s\"'<>|;&`]+")
HINT_HEADER = "Task file hints:"
SETUP_PATH_STEP_TYPES = {"download", "upload_file", "open", "launch"}
COMMAND_PATH_STEP_TYPES = {"launch"}
INFRA_PATH_PREFIXES = (
    "/home/user/.local/",
    "/home/user/CLI-Anything/",
)


def _clean_guest_path(path: str) -> str:
    return path.rstrip(".,;:)]}")


def _is_guest_path(path: Any) -> bool:
    return isinstance(path, str) and path.startswith("/home/user/")


def _is_task_file_path(path: Any) -> bool:
    if not _is_guest_path(path):
        return False
    return not any(path.startswith(prefix) for prefix in INFRA_PATH_PREFIXES)


def _dedupe(paths: Iterable[str]) -> List[str]:
    seen = set()
    out = []
    for path in paths:
        path = _clean_guest_path(path)
        if path and path not in seen:
            seen.add(path)
            out.append(path)
    return out


def _paths_from_command(command: Any) -> List[str]:
    if isinstance(command, str):
        return [_clean_guest_path(match.group(0)) for match in GUEST_PATH_RE.finditer(command)]
    if isinstance(command, list):
        paths = []
        for item in command:
            if _is_guest_path(item):
                paths.append(item)
            elif isinstance(item, str):
                paths.extend(_paths_from_command(item))
        return paths
    return []


def _extract_setup_paths(config: Any) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    if not isinstance(config, list):
        return rows

    for step in config:
        if not isinstance(step, dict):
            continue
        step_type = str(step.get("type") or "config")
        if step_type not in SETUP_PATH_STEP_TYPES:
            continue
        params = step.get("parameters") or {}
        if not isinstance(params, dict):
            continue

        files = params.get("files")
        if isinstance(files, list):
            for file_spec in files:
                if not isinstance(file_spec, dict):
                    continue
                path = file_spec.get("path")
                if _is_task_file_path(path):
                    rows.append({"path": _clean_guest_path(path), "source": step_type})

        path = params.get("path")
        if _is_task_file_path(path):
            rows.append({"path": _clean_guest_path(path), "source": step_type})

        if step_type in COMMAND_PATH_STEP_TYPES:
            for path in _paths_from_command(params.get("command")):
                if _is_task_file_path(path):
                    rows.append({"path": path, "source": step_type})

    return rows


def _extract_result_paths(evaluator: Any) -> List[Dict[str, str]]:
    if not isinstance(evaluator, dict):
        return []
    result = evaluator.get("result")
    if not isinstance(result, dict):
        return []
    path = result.get("path")
    if not _is_guest_path(path):
        return []
    return [{"path": _clean_guest_path(path), "source": "evaluator.result"}]


def extract_task_path_hints(example: Dict[str, Any]) -> Dict[str, List[Dict[str, str]]]:
    """Extract VM file paths that are explicitly declared by an OSWorld task."""

    setup_rows = _extract_setup_paths(example.get("config"))

    setup_paths = _dedupe(row["path"] for row in setup_rows)

    def first_source(rows: List[Dict[str, str]], path: str) -> str:
        for row in rows:
            if row["path"] == path:
                return row["source"]
        return "config"

    return {
        "initial_or_opened_files": [
            {"path": path, "source": first_source(setup_rows, path)}
            for path in setup_paths
        ],
        "result_or_save_targets": [],
    }


def render_task_path_hints(hints: Dict[str, List[Dict[str, str]]]) -> str:
    initial = hints.get("initial_or_opened_files") or []
    if not initial:
        return ""

    paths = ", ".join(row["path"] for row in initial)
    return f"{HINT_HEADER} The task file is located at: {paths}."


def augment_instruction_with_task_paths(instruction: str, example: Dict[str, Any]) -> Tuple[str, Dict[str, List[Dict[str, str]]]]:
    """Append task file path hints to an instruction when the example declares paths."""

    hints = extract_task_path_hints(example)
    rendered = render_task_path_hints(hints)
    if not rendered or HINT_HEADER in instruction:
        return instruction, hints
    return f"{instruction.rstrip()}\n\n{rendered}", hints
