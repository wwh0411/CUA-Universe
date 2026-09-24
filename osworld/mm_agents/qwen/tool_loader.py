"""
Resolves a task's `tools` field into a flat list of CLI tool dicts.

Syntax supported:
  "*"                                    -> all tools in all files in tool_dir
  "cli-anything-drawio"                  -> all tools in that file
  "cli-anything-drawio.drawio_add_shape" -> single tool by name

Duplicates (same name) are silently deduplicated, preserving first occurrence.
"""
import glob
import json
import os
from typing import Dict, List, Optional


DEFAULT_TOOL_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "tool_definitions"
)

_REQUIRED_KEYS = {"name", "description", "usage"}


def _validate_entry(entry: Dict, source: str) -> None:
    missing = _REQUIRED_KEYS - entry.keys()
    if missing:
        raise ValueError(
            f"Tool entry in '{source}' is missing required keys: {missing}. "
            f"Entry: {entry}"
        )


def _load_registry(registry_path: str) -> List[Dict]:
    with open(registry_path, "r", encoding="utf-8") as f:
        registry: List[Dict] = json.load(f)
    source = os.path.basename(registry_path)
    for entry in registry:
        _validate_entry(entry, source)
    return registry


def load_tools(tools_field: List[str], tool_dir: Optional[str] = None) -> List[Dict]:
    """
    Args:
        tools_field: list of strings from task JSON's "tools" key.
                     Each entry is one of:
                       "*"                      -> all tools in all files
                       "file-name"              -> all tools in that file
                       "file-name.tool_name"    -> single tool by name
        tool_dir:    path to tool_definitions/ directory. Defaults to DEFAULT_TOOL_DIR.
    Returns:
        Flat list of tool dicts (deduplicated by name), each with keys:
        name, description, usage.
    """
    if not tools_field:
        return []

    resolved_dir = tool_dir or DEFAULT_TOOL_DIR
    seen: Dict[str, bool] = {}
    result: List[Dict] = []

    def _append(tool: Dict) -> None:
        if tool["name"] not in seen:
            seen[tool["name"]] = True
            result.append(tool)

    for entry in tools_field:
        if entry == "*":
            pattern = os.path.join(resolved_dir, "*.json")
            files = sorted(glob.glob(pattern))
            if not files:
                raise FileNotFoundError(
                    f"No tool definition files found in: {resolved_dir}"
                )
            for fpath in files:
                for tool in _load_registry(fpath):
                    _append(tool)
            continue

        if "." in entry:
            file_name, tool_name = entry.split(".", 1)
        else:
            file_name, tool_name = entry, None

        registry_path = os.path.join(resolved_dir, f"{file_name}.json")
        if not os.path.exists(registry_path):
            raise FileNotFoundError(
                f"Tool registry file not found: {registry_path}"
            )

        registry = _load_registry(registry_path)

        if tool_name is None:
            for tool in registry:
                _append(tool)
        else:
            match = next((t for t in registry if t["name"] == tool_name), None)
            if match is None:
                raise ValueError(
                    f"Tool '{tool_name}' not found in '{file_name}.json'. "
                    f"Available: {[t['name'] for t in registry]}"
                )
            _append(match)

    return result
