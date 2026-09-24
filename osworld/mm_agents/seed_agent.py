from __future__ import annotations

import base64
import copy
import io
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple, Union

import requests
from PIL import Image

try:
    from loguru import logger
except ImportError:  # Keeps parser-only tests usable in lightweight environments.
    logger = logging.getLogger(__name__)

try:
    from ui_tars.action_parser import parsing_response_to_pyautogui_code
except ImportError:  # The rollout can still use the local GUI conversion fallback.
    parsing_response_to_pyautogui_code = None

try:
    from volcenginesdkarkruntime import Ark
except ImportError:  # Raised only when a real Ark request is attempted.
    Ark = None

FINISH_WORD = "finished"
WAIT_WORD = "wait"
ENV_FAIL_WORD = "error_env"
CALL_USER = "call_user"
INFEASIBLE = "infeasible"

GUI_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "click",
            "parameters": {
                "type": "object",
                "properties": {
                    "point": {
                        "type": "string",
                        "description": "Click coordinates. The format is: <point>x y</point>"
                    }
                },
                "required": [
                    "point"
                ]
            },
            "description": "Mouse left single click action."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "left_double",
            "parameters": {
                "type": "object",
                "properties": {
                    "point": {
                        "type": "string",
                        "description": "Click coordinates. The format is: <point>x y</point>"
                    }
                },
                "required": [
                    "point"
                ]
            },
            "description": "Mouse left double click action."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "right_single",
            "parameters": {
                "type": "object",
                "properties": {
                    "point": {
                        "type": "string",
                        "description": "Click coordinates. The format is: <point>x y</point>"
                    }
                },
                "required": [
                    "point"
                ]
            },
            "description": "Mouse right single click action."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "drag",
            "parameters": {
                "type": "object",
                "properties": {
                    "start_point": {
                        "type": "string",
                        "description": "Drag start point. The format is: <point>x y</point>"
                    },
                    "end_point": {
                        "type": "string",
                        "description": "Drag end point. The format is: <point>x y</point>"
                    }
                },
                "required": [
                    "start_point",
                    "end_point"
                ]
            },
            "description": "Mouse left button drag action."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "scroll",
            "parameters": {
                "type": "object",
                "properties": {
                    "point": {
                        "type": "string",
                        "description": "Scroll start position. If not specified, default to execute on the current mouse position. The format is: <point>x y</point>"
                    },
                    "direction": {
                        "type": "string",
                        "description": "Scroll direction.",
                        "enum": [
                            "up",
                            "down",
                            "left",
                            "right"
                        ]
                    }
                },
                "required": [
                    "direction"
                ]
            },
            "description": "Scroll action."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "move_to",
            "parameters": {
                "type": "object",
                "properties": {
                    "point": {
                        "type": "string",
                        "description": "Target coordinates. The format is: <point>x y</point>"
                    }
                },
                "required": [
                    "point"
                ]
            },
            "description": "Mouse move action."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "mouse_down",
            "parameters": {
                "type": "object",
                "properties": {
                    "point": {
                        "type": "string",
                        "description": "Mouse down position. If not specified, default to execute on the current mouse position. The format is: <point>x y</point>"
                    },
                    "button": {
                        "type": "string",
                        "description": "Down button. Default to left.",
                        "enum": [
                            "left",
                            "right"
                        ]
                    }
                },
                "required": []
            },
            "description": "Mouse down action."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "mouse_up",
            "parameters": {
                "type": "object",
                "properties": {
                    "point": {
                        "type": "string",
                        "description": "Mouse up position. If not specified, default to execute on the current mouse position. The format is: <point>x y</point>"
                    },
                    "button": {
                        "type": "string",
                        "description": "Up button. Default to left.",
                        "enum": [
                            "left",
                            "right"
                        ]
                    }
                },
                "required": []
            },
            "description": "Mouse up action."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "type",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "Type content. If you want to submit your input, use \n at the end of content."
                    }
                },
                "required": [
                    "content"
                ]
            },
            "description": "Type content."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "hotkey",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {
                        "type": "string",
                        "description": "Hotkeys you want to press. Split keys with a space and use lowercase."
                    }
                },
                "required": [
                    "key"
                ]
            },
            "description": "Press hotkey."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "press",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {
                        "type": "string",
                        "description": "Key you want to press. Only one key can be pressed at one time."
                    }
                },
                "required": [
                    "key"
                ]
            },
            "description": "Press key."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "release",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {
                        "type": "string",
                        "description": "Key you want to release. Only one key can be released at one time."
                    }
                },
                "required": [
                    "key"
                ]
            },
            "description": "Release key."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "finished",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "Provide the final answer or response to complete the task."
                    }
                },
                "required": []
            },
            "description": "This function is used to indicate the completion of a task by providing the final answer or response."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "call_user",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "Message or information displayed to the user to request their input, feedback, or guidance."
                    }
                },
                "required": []
            },
            "description": "This function is used to interact with the user by displaying a message and requesting their input, feedback, or guidance."
        }
    },
    {
        "type": "function",
        "function": {
            "name": "wait",
            "parameters": {
                "type": "object",
                "properties": {
                    "time": {
                        "type": "integer",
                        "description": "Wait time in seconds."
                    }
                },
                "required": []
            },
            "description": "Wait for a while."
        }
    },
    {
        "type": "function",
        "function": {
          "name": "infeasible",
          "parameters": {
            "type": "object",
            "properties": {
              "content": {
                "type": "string",
                "description": "Message or information displayed to the user to explain why the current task is infeasible."
              }
            },
            "required": ["content"]
          },
          "description": "This function is used to indicate that the current task is infeasible thus agent ends the task."
        }
    }
]

THINK_TAG = "think_never_used_51bce0c785ca2f68081bfa7d91973934"
SEED_TOOL_CALL_TAG = "seed:tool_call_never_used_51bce0c785ca2f68081bfa7d91973934"
SEED_FUNCTION_TAG = "function_never_used_51bce0c785ca2f68081bfa7d91973934"
SEED_PARAMETER_TAG = "parameter_never_used_51bce0c785ca2f68081bfa7d91973934"

CLI_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "execute_cli",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": (
                        "One complete shell command to execute inside the VM. "
                        "Do not combine commands with &&, ||, ;, pipes, or background operators."
                    ),
                },
            },
            "required": ["command"],
        },
        "description": (
            "Execute one complete shell command inside the VM. This is the only way to run shell commands."
        ),
    },
}

_SEED_FUNCTION_PATTERN = re.compile(
    rf"<{re.escape(SEED_FUNCTION_TAG)}=(?P<name>[^>\s]+)>(?P<body>.*?)</{re.escape(SEED_FUNCTION_TAG)}>",
    re.DOTALL,
)
_SEED_PARAMETER_PATTERN = re.compile(
    rf"<{re.escape(SEED_PARAMETER_TAG)}=(?P<name>[^>\s]+)>(?P<value>.*?)</{re.escape(SEED_PARAMETER_TAG)}>",
    re.DOTALL,
)
_SEED_LEGACY_FUNCTION_PATTERN = re.compile(
    r"<function=(?P<name>[^>\s]+)>(?P<body>.*?)</function>",
    re.DOTALL,
)
_SEED_LEGACY_TERMINAL_PATTERN = re.compile(
    rf"^<(?P<name>{FINISH_WORD}|{WAIT_WORD}|{ENV_FAIL_WORD}|{CALL_USER}|{INFEASIBLE})"
    r"(?:\s[^>]*)?>(?P<body>.*?)</(?P=name)>$",
    re.DOTALL,
)
_SEED_LEGACY_SELF_CLOSING_PATTERN = re.compile(
    rf"^<(?P<name>{FINISH_WORD}|{WAIT_WORD}|{ENV_FAIL_WORD}|{CALL_USER}|{INFEASIBLE})\s*/>$",
    re.DOTALL,
)
_SEED_SIMPLE_PARAMETER_PATTERN = re.compile(
    r"<(?P<name>[A-Za-z_][A-Za-z0-9_-]*)>(?P<value>.*?)</(?P=name)>",
    re.DOTALL,
)
_SEED_FUNCTION_CALL_JSON_PATTERN = re.compile(
    r"<\|FunctionCallBegin\|>\s*(?P<payload>.*?)\s*<\|FunctionCallEnd\|>",
    re.DOTALL,
)
_DISALLOWED_CLI_CHAIN_PATTERN = re.compile(r"&&|\|\||[;|&]|[\r\n]")


class SeedActionParseError(ValueError):
    """Raised when a Seed XML action does not satisfy the runner action contract."""


def _schema_function_names(schemas: List[dict]) -> set[str]:
    names: set[str] = set()
    for schema in schemas:
        function = schema.get("function") if isinstance(schema, dict) else None
        name = function.get("name") if isinstance(function, dict) else None
        if isinstance(name, str) and name:
            names.add(name)
    return names


def _schema_required_parameters(schemas: List[dict]) -> Dict[str, set[str]]:
    required: Dict[str, set[str]] = {}
    for schema in schemas:
        function = schema.get("function") if isinstance(schema, dict) else None
        name = function.get("name") if isinstance(function, dict) else None
        parameters = function.get("parameters") if isinstance(function, dict) else None
        if not isinstance(name, str) or not isinstance(parameters, dict):
            continue
        required[name] = {
            str(parameter)
            for parameter in parameters.get("required", [])
            if isinstance(parameter, str)
        }
    return required


def _extract_response_parts(response: object) -> Tuple[str, str]:
    text = "" if response is None else str(response)
    closing_tag = f"</{THINK_TAG}>"
    opening_tag = f"<{THINK_TAG}>"
    if closing_tag not in text:
        return "", text
    thought, content = text.split(closing_tag, 1)
    return thought.replace(opening_tag, "", 1), content


def _action_parameters(body: str) -> Dict[str, str]:
    parameters = {
        match.group("name").strip(): match.group("value").strip()
        for match in _SEED_PARAMETER_PATTERN.finditer(body)
    }
    if parameters:
        return parameters
    return {
        match.group("name").strip(): match.group("value").strip()
        for match in _SEED_SIMPLE_PARAMETER_PATTERN.finditer(body)
    }


def _parse_function_call_json(payload: str) -> List[Dict[str, Any]]:
    try:
        calls = json.loads(payload)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise SeedActionParseError(f"Invalid FunctionCallBegin payload: {exc}") from exc
    if isinstance(calls, dict):
        calls = [calls]
    if not isinstance(calls, list):
        raise SeedActionParseError("FunctionCallBegin payload must be an object or list of objects")

    parsed: List[Dict[str, Any]] = []
    for call in calls:
        if not isinstance(call, dict):
            raise SeedActionParseError("FunctionCallBegin entries must be objects")
        function = call.get("function")
        name = call.get("name")
        parameters = call.get("parameters")
        if isinstance(function, dict):
            name = name or function.get("name")
            parameters = parameters if parameters is not None else function.get("arguments")
        if not isinstance(name, str) or not name.strip():
            raise SeedActionParseError("FunctionCallBegin entry is missing a function name")
        if isinstance(parameters, str):
            try:
                parameters = json.loads(parameters)
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise SeedActionParseError(
                    f"FunctionCallBegin arguments for {name!r} are not JSON: {exc}"
                ) from exc
        if parameters is None:
            parameters = {}
        if not isinstance(parameters, dict):
            raise SeedActionParseError(f"FunctionCallBegin arguments for {name!r} must be an object")
        parsed.append({
            "function": name.strip(),
            "parameters": {str(key): str(value) for key, value in parameters.items()},
        })
    return parsed


def _field(value: object, name: str, default: object = None) -> object:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _append_native_tool_call_deltas(
    accumulator: Dict[int, Dict[str, Any]], calls: object
) -> None:
    """Collect OpenAI-style streaming tool deltas without executing them."""
    if not isinstance(calls, (list, tuple)):
        return
    for fallback_index, call in enumerate(calls):
        raw_index = _field(call, "index", fallback_index)
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            index = fallback_index
        entry = accumulator.setdefault(index, {"name": "", "arguments": ""})
        function = _field(call, "function")
        name = _field(function, "name") if function is not None else _field(call, "name")
        arguments = (
            _field(function, "arguments")
            if function is not None else _field(call, "arguments", _field(call, "parameters"))
        )
        if isinstance(name, str) and name:
            entry["name"] = name
        if isinstance(arguments, dict):
            entry["arguments"] = arguments
        elif isinstance(arguments, str) and arguments:
            if isinstance(entry.get("arguments"), str):
                entry["arguments"] += arguments


def _native_tool_deltas_to_seed_content(accumulator: Dict[int, Dict[str, Any]]) -> str:
    """Convert complete native tool deltas into the parser's inert JSON format."""
    calls: List[Dict[str, Any]] = []
    for _index, entry in sorted(accumulator.items()):
        name = entry.get("name")
        arguments = entry.get("arguments", "")
        if not isinstance(name, str) or not name:
            continue
        if isinstance(arguments, str):
            try:
                parameters = json.loads(arguments or "{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
        else:
            parameters = arguments
        if not isinstance(parameters, dict):
            continue
        calls.append({"name": name, "parameters": parameters})
    if not calls:
        return ""
    return (
        "<|FunctionCallBegin|>"
        + json.dumps(calls, ensure_ascii=False)
        + "<|FunctionCallEnd|>"
    )


def _validate_seed_actions(
    parsed: List[Dict[str, Any]],
    *,
    allowed: set[str],
    required_parameters: Dict[str, set[str]],
    use_cli: bool,
    registry_names: set[str],
) -> List[Dict[str, Any]]:
    for action in parsed:
        name = action.get("function")
        if name not in allowed:
            if name == "execute_cli" and not use_cli:
                raise SeedActionParseError("execute_cli was requested while CLI mode is disabled")
            raise SeedActionParseError(f"Unsupported Seed function: {name}")
        parameters = action.get("parameters")
        if not isinstance(parameters, dict):
            raise SeedActionParseError(f"Seed function {name!r} has invalid parameters")
        missing = required_parameters.get(name, set()) - set(parameters)
        if missing:
            raise SeedActionParseError(
                f"Seed function {name!r} is missing required parameter(s): {', '.join(sorted(missing))}"
            )

    cli_actions = [action for action in parsed if action["function"] == "execute_cli"]
    if cli_actions:
        if len(parsed) != 1:
            raise SeedActionParseError(
                "execute_cli must be the only function in a Seed response; do not mix CLI and GUI actions"
            )
        cli_actions[0]["parameters"]["command"] = validate_cli_command(
            cli_actions[0]["parameters"].get("command"), registry_names
        )
    return parsed


def validate_cli_command(command: object, registry_names: Optional[set[str]] = None) -> str:
    """Validate the one-command contract shared with the rollout VM executor."""
    if not isinstance(command, str) or not command.strip():
        raise SeedActionParseError("execute_cli requires a non-empty command")
    command = command.strip()
    if _DISALLOWED_CLI_CHAIN_PATTERN.search(command):
        raise SeedActionParseError(
            "execute_cli accepts exactly one shell command; do not use &&, ||, ;, pipes, "
            "background operators, or newlines"
        )
    if registry_names and command.split(maxsplit=1)[0] in registry_names:
        raise SeedActionParseError(
            "CLI registry names are metadata, not shell executables; call the complete command form instead"
        )
    return command


def parse_seed_xml_actions(
    response: str,
    *,
    use_cli: bool = False,
    tools: Optional[List[dict]] = None,
) -> List[Dict[str, Any]]:
    """Parse Seed's XML function protocol without executing any action locally."""
    schemas = list(GUI_TOOL_SCHEMAS)
    if use_cli:
        schemas.append(CLI_TOOL_SCHEMA)
    allowed = _schema_function_names(schemas)
    required_parameters = _schema_required_parameters(schemas)
    # Older Seed outputs may still use error_env even though it is not advertised.
    allowed.add(ENV_FAIL_WORD)
    registry_names = {
        str(tool.get("name"))
        for tool in (tools or [])
        if isinstance(tool, dict) and isinstance(tool.get("name"), str)
    }

    # Seed reasoning often contains XML-like examples. Only parse the action
    # content emitted after its private think tag, never the reasoning itself.
    _thought, action_text = _extract_response_parts(response)
    parsed: List[Dict[str, Any]] = []
    for match in _SEED_FUNCTION_PATTERN.finditer(action_text):
        parsed.append({
            "function": match.group("name").strip(),
            "parameters": _action_parameters(match.group("body")),
        })

    # Seed variants in the Ark endpoint occasionally omit the long wrapper,
    # while retaining an otherwise unambiguous function representation.
    if not parsed:
        for match in _SEED_LEGACY_FUNCTION_PATTERN.finditer(action_text):
            parsed.append({
                "function": match.group("name").strip(),
                "parameters": _action_parameters(match.group("body")),
            })
    if not parsed:
        json_match = _SEED_FUNCTION_CALL_JSON_PATTERN.search(action_text)
        if json_match:
            parsed = _parse_function_call_json(json_match.group("payload"))
    if not parsed:
        terminal_match = _SEED_LEGACY_TERMINAL_PATTERN.fullmatch(action_text.strip())
        self_closing_match = _SEED_LEGACY_SELF_CLOSING_PATTERN.fullmatch(action_text.strip())
        if terminal_match:
            body = terminal_match.group("body").strip()
            parameters = {"content": body} if body else {}
            parsed = [{"function": terminal_match.group("name"), "parameters": parameters}]
        elif self_closing_match:
            parsed = [{"function": self_closing_match.group("name"), "parameters": {}}]

    return _validate_seed_actions(
        parsed,
        allowed=allowed,
        required_parameters=required_parameters,
        use_cli=use_cli,
        registry_names=registry_names,
    )


def _is_explicit_completion_summary(content: str) -> bool:
    """Recognize only an unambiguous natural-language completion response."""
    normalized = re.sub(r"\s+", " ", content or "").strip().lower()
    if not normalized or len(normalized) > 4000:
        return False
    return bool(re.search(
        r"\b(task (?:is )?completed|task completed|all (?:task )?requirements (?:are )?met|"
        r"all requested (?:changes|edits|steps) (?:are )?completed|work has been completed)\b",
        normalized,
    ))


def render_cli_tool_directory(tools: Optional[List[dict]]) -> str:
    """Render registry metadata as concrete commands rather than executable aliases."""
    lines = [
        "Available CLI command forms (replace placeholders with task values):",
    ]
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        name = str(tool.get("name", "")).strip()
        usage = str(tool.get("usage", "")).strip()
        description = str(tool.get("description", "")).strip()
        if not usage:
            continue
        if usage.startswith("cli-anything-blender"):
            description = (
                f"{description} "
                "Indomain Blender note: this command operates on the current prepared .blend scene; "
                "do not create or search for a .blend-cli.json sidecar."
            ).strip()
        metadata = f"Registry metadata: {name}. " if name else ""
        detail = f" - {description}" if description else ""
        lines.append(f"- `{usage}`{detail} ({metadata}run the command shown, never the registry name.)")
    if len(lines) == 1:
        lines.append("- No registry entries were supplied. Use only complete commands you can justify from the task.")
    return "\n".join(lines)


def render_seed_function_definitions(schemas: List[dict]) -> str:
    """Render schemas in the compact shape used by Seed's XML prompt."""
    rendered: List[str] = []
    for schema in schemas:
        function = schema.get("function") if isinstance(schema, dict) else None
        if not isinstance(function, dict):
            continue
        name = function.get("name")
        if not isinstance(name, str) or not name:
            continue
        rendered.append(json.dumps({
            "type": "function",
            "name": name,
            "parameters": function.get("parameters", {}),
            "description": function.get("description", ""),
        }, ensure_ascii=False))
    return "\n".join(rendered)


def _cli_path_hint(path_hint_mode: str) -> str:
    if path_hint_mode == "discover":
        return "Discover needed paths from the task, screenshot, and CLI output; do not invent paths."
    if path_hint_mode == "vscode_paths":
        return (
            "Discover needed paths from the task, screenshot, and CLI output. For VS Code settings, inspect "
            "known workspace or user settings paths before editing."
        )
    return ""


def _point_from_seed(value: object, width: int, height: int, input_swap: bool) -> Tuple[int, int]:
    numbers = re.findall(r"[-+]?\d+(?:\.\d+)?", str(value or ""))
    if len(numbers) < 2:
        raise SeedActionParseError(f"Expected a coordinate pair, got {value!r}")
    x = float(numbers[0])
    y = float(numbers[1])
    if abs(x) <= 1 and abs(y) <= 1:
        x *= width
        y *= height
    else:
        x = x * width / 1000
        y = y * height / 1000
    if input_swap:
        x, y = y, x
    return int(round(x)), int(round(y))


def _fallback_gui_to_pyautogui(
    parsed_response: Dict[str, Any], height: int, width: int, input_swap: bool
) -> str:
    """Small compatibility fallback when ui-tars is unavailable in the rollout environment."""
    action_type = parsed_response["action_type"]
    inputs = parsed_response.get("action_inputs", {}) or {}
    if action_type in {"click", "left_double", "right_single", "move_to"}:
        x, y = _point_from_seed(inputs.get("point"), width, height, input_swap)
        command = {
            "click": "click",
            "left_double": "doubleClick",
            "right_single": "rightClick",
            "move_to": "moveTo",
        }[action_type]
        return f"pyautogui.{command}({x}, {y})"
    if action_type == "drag":
        x1, y1 = _point_from_seed(inputs.get("start_point"), width, height, input_swap)
        x2, y2 = _point_from_seed(inputs.get("end_point"), width, height, input_swap)
        return f"pyautogui.moveTo({x1}, {y1}); pyautogui.dragTo({x2}, {y2}, duration=0.2)"
    if action_type == "scroll":
        point = inputs.get("point")
        prefix = ""
        if point:
            x, y = _point_from_seed(point, width, height, input_swap)
            prefix = f"pyautogui.moveTo({x}, {y}); "
        direction = str(inputs.get("direction", "down")).lower()
        amount = 3 if direction in {"up", "right"} else -3
        return prefix + f"pyautogui.scroll({amount})"
    if action_type == "mouse_down":
        point = inputs.get("point")
        button = json.dumps(str(inputs.get("button", "left")))
        if point:
            x, y = _point_from_seed(point, width, height, input_swap)
            return f"pyautogui.mouseDown({x}, {y}, button={button})"
        return f"pyautogui.mouseDown(button={button})"
    if action_type == "mouse_up":
        point = inputs.get("point")
        button = json.dumps(str(inputs.get("button", "left")))
        if point:
            x, y = _point_from_seed(point, width, height, input_swap)
            return f"pyautogui.mouseUp({x}, {y}, button={button})"
        return f"pyautogui.mouseUp(button={button})"
    if action_type == "type":
        return f"pyautogui.write({json.dumps(str(inputs.get('content', '')), ensure_ascii=False)})"
    if action_type == "hotkey":
        keys = [key for key in str(inputs.get("key", "")).split() if key]
        return "pyautogui.hotkey(" + ", ".join(json.dumps(key) for key in keys) + ")"
    if action_type == "press":
        return f"pyautogui.press({json.dumps(str(inputs.get('key', '')))})"
    if action_type == "release":
        return f"pyautogui.keyUp({json.dumps(str(inputs.get('key', '')))})"
    raise SeedActionParseError(f"No GUI conversion available for {action_type}")


def _gui_to_pyautogui(parsed_response: Dict[str, Any], height: int, width: int, input_swap: bool) -> str:
    if parsing_response_to_pyautogui_code is not None:
        try:
            return parsing_response_to_pyautogui_code(parsed_response, height, width, input_swap)
        except (KeyError, SyntaxError, TypeError, ValueError):
            # ui-tars releases disagree on point serialization; retain Seed's tolerant parser.
            pass
    return _fallback_gui_to_pyautogui(parsed_response, height, width, input_swap)

def modify_conversations(conversations):
    new_conversations = []
    for conversation in conversations:
        if isinstance(conversation["content"], list):
            if "type" in conversation["content"][0] and conversation["content"][0]["type"] == "image_url":
                conversation["content"][0]["image_url"]["detail"] = "high"
        new_conversations.append(conversation)
    return new_conversations

class SeedAgent:
    """
    UI-TARS Agent based on Seed1.5-VL model implementation.
    Integrates the GUI folder UI-TARS-1.5 implementation with the mm_agents architecture.
    """
    
    def __init__(
        self,
        # Model settings
        model: str,
        model_type: str,
        # Generation settings
        max_tokens: int,
        top_p: Optional[float],
        temperature: float,
        
        # History settings
        max_trajectory_length: Optional[int],
        history_n: Optional[int],
        
        # Outside infos
        max_steps: int = 100,
        
        # UI-TARS specific settings
        use_thinking: bool = True,
        resize_image: bool = False,
        resized_image_width: int = 1920,
        resized_image_height: int = 1080,
        use_cli: bool = False,
        tools: Optional[List[dict]] = None,
        cli_strict: bool = False,
        cli_path_hint_mode: str = "none",
        cli_gui_sync_hint: str = "",
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        request_timeout: Optional[float] = None,
    ):
        """
        Initialize Seed16 Agent.
        
        Args:
            model: Model name, defaults to doubao-1-5-thinking-vision-pro-250428
            api_key: API key for the model service
            base_url: Base URL for the API service
            max_tokens: Maximum tokens to generate
            top_p: Top-p sampling parameter
            temperature: Temperature for sampling
            max_trajectory_length: Maximum trajectory history length
            screenshot_pyautogui_prompt: Prompt version
            max_steps: Maximum steps for the agent
            use_thinking: Whether to use thinking mode
            use_cli: Enable the separate Seed execute_cli XML function.
            tools: CLI registry entries rendered as complete command forms.
            cli_strict: Require execute_cli for registry-covered file operations.
            cli_path_hint_mode: Optional non-task-specific path discovery hint.
            cli_gui_sync_hint: Adapter-provided GUI synchronization hint.
            request_timeout: Per-request Ark/HTTP timeout in seconds. Defaults to
                OSWORLD_SEED_TIMEOUT or 180 seconds.
        """

        self.model = model
        self.max_trajectory_length = max_trajectory_length
        self.logger = logger
        self.thoughts = []
        self.actions = []
        self.observations = []
        self.history_images = []
        self.history_responses = []
        self.cli_results: Dict[int, str] = {}
        self.last_messages_raw: List[Dict[str, Any]] = []
        self.last_messages: List[Dict[str, Any]] = []
        
        self.system_prompt = "You are provided with a task description, a history of previous actions, and corresponding screenshots. Your goal is to perform the next action to complete the task. Please note that if performing the same action multiple times results in a static screen with no changes, you should attempt a modified or alternative action."
        
        self.action_parse_res_factor = 1000
        self.model_type = model_type
        self.history_n = max(1, int(history_n or 1))
        self.top_p = top_p
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.platform = "ubuntu"
        self.use_thinking = use_thinking
        self.use_cli = bool(use_cli)
        self.cli_tools = list(tools or [])
        self.cli_strict = bool(cli_strict)
        self.cli_path_hint_mode = cli_path_hint_mode or "none"
        self.cli_gui_sync_hint = cli_gui_sync_hint or ""
        self.api_key = api_key or os.environ.get("DOUBAO_API_KEY", "")
        self.base_url = base_url or os.environ.get("DOUBAO_API_URL", "")
        try:
            configured_timeout = (
                request_timeout
                if request_timeout is not None
                else os.environ.get("OSWORLD_SEED_TIMEOUT", "180")
            )
            self.request_timeout = max(1.0, float(configured_timeout))
        except (TypeError, ValueError):
            self.request_timeout = 180.0
        self.token_usage = self._empty_token_usage()

        # Keep Seed on Ark's streaming XML path in both modes. `use_thinking`
        # only controls whether the Ark request asks for reasoning content.
        self.inference_func = self.inference_with_thinking_ark
        self.resize_image = resize_image
        self.resized_image_width = resized_image_width
        self.resized_image_height = resized_image_height
        self.input_swap = False
    
    def reset(self, _logger=None, vm_ip=None, **kwargs):
        global logger
        logger = _logger if _logger is not None else logging.getLogger("desktopenv.agent")

        self.vm_ip = vm_ip

        self.thoughts = []
        self.actions = []
        self.observations = []
        self.history_images = []
        self.history_responses = []
        self.cli_results = {}
        self.last_messages_raw = []
        self.last_messages = []
        self.token_usage = self._empty_token_usage()

    def pretty_print_messages(self, messages):
        """Pretty print messages while hiding base64 encoded images."""
        def format_message(msg):
            if not isinstance(msg, dict):
                return str(msg)
            
            formatted = {}
            for key, value in msg.items():
                if key == "content":
                    if isinstance(value, list):
                        formatted_content = []
                        for item in value:
                            if isinstance(item, dict) and "type" in item:
                                if item["type"] == "image_url" and "image_url" in item:
                                    # Replace base64 image with placeholder
                                    formatted_content.append({
                                        "type": "image_url",
                                        "image_url": {"url": "[BASE64_IMAGE_DATA]"}
                                    })
                                else:
                                    formatted_content.append(item)
                            else:
                                formatted_content.append(item)
                        formatted[key] = formatted_content
                    else:
                        formatted[key] = value
                else:
                    formatted[key] = value
            return formatted

        if isinstance(messages, list):
            return [format_message(msg) for msg in messages]
        return format_message(messages)

    @staticmethod
    def _empty_token_usage() -> Dict[str, Any]:
        return {
            "request_count": 0,
            "reported_usage_calls": 0,
            "missing_usage_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cached_input_tokens": 0,
            "reasoning_output_tokens": 0,
            "per_request": [],
            "telemetry_failures": [],
        }

    @staticmethod
    def _usage_value(usage: object, key: str, default: int = 0) -> int:
        if usage is None:
            return default
        if isinstance(usage, dict):
            value = usage.get(key, default)
        else:
            value = getattr(usage, key, default)
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return default

    def _begin_token_request(self) -> None:
        self.token_usage["request_count"] += 1

    def _record_usage(self, usage: object) -> bool:
        prompt_tokens = self._usage_value(usage, "prompt_tokens") or self._usage_value(usage, "input_tokens")
        completion_tokens = self._usage_value(usage, "completion_tokens") or self._usage_value(usage, "output_tokens")
        total_tokens = self._usage_value(usage, "total_tokens") or prompt_tokens + completion_tokens
        if not (prompt_tokens or completion_tokens or total_tokens):
            return False
        normalized = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "cached_input_tokens": self._usage_value(usage, "cached_input_tokens"),
            "reasoning_output_tokens": self._usage_value(usage, "reasoning_output_tokens"),
        }
        for key, value in normalized.items():
            self.token_usage[key] += value
        self.token_usage["reported_usage_calls"] += 1
        self.token_usage["per_request"].append(normalized)
        return True

    def _finish_token_request(self, recorded: bool, error: Optional[Exception] = None) -> None:
        if recorded:
            return
        self.token_usage["missing_usage_calls"] += 1
        if error is not None:
            self.token_usage["telemetry_failures"].append(str(error))
        self.token_usage["per_request"].append({
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cached_input_tokens": 0,
            "reasoning_output_tokens": 0,
        })

    def episode_token_usage(self) -> Dict[str, Any]:
        usage = self.token_usage
        return {
            "request_count": int(usage["request_count"]),
            "reported_usage_calls": int(usage["reported_usage_calls"]),
            "missing_usage_calls": int(usage["missing_usage_calls"]),
            "telemetry_failures": list(usage["telemetry_failures"]),
            "prompt_tokens": int(usage["prompt_tokens"]),
            "completion_tokens": int(usage["completion_tokens"]),
            "total_tokens": int(usage["total_tokens"]),
            "cached_input_tokens": int(usage["cached_input_tokens"]),
            "reasoning_output_tokens": int(usage["reasoning_output_tokens"]),
            "complete": usage["missing_usage_calls"] == 0,
            "per_request": list(usage["per_request"]),
        }

    def last_token_usage(self) -> Optional[Dict[str, Any]]:
        per_request = self.token_usage.get("per_request", [])
        return per_request[-1] if per_request else None

    def _build_cli_function_prompt(self) -> str:
        schemas = GUI_TOOL_SCHEMAS + [CLI_TOOL_SCHEMA]
        schemas_text = render_seed_function_definitions(schemas)
        strict_rule = (
            "When a listed CLI command covers a file inspection, edit, save, export, or verification, you must use "
            "execute_cli instead of GUI menus, dialogs, or manual typing."
            if self.cli_strict
            else
            "Prefer execute_cli for file inspection, edits, saves, exports, and verification when a listed command covers the operation; use GUI only when visual interaction is more appropriate."
        )
        path_hint = _cli_path_hint(self.cli_path_hint_mode)
        sync_hint = " ".join(self.cli_gui_sync_hint.split())
        extra_hints = "\n".join(f"- {hint}" for hint in (path_hint, sync_hint) if hint)
        xml_call = (
            f"<{THINK_TAG}>brief reasoning</{THINK_TAG}>\n"
            f"<{SEED_TOOL_CALL_TAG}><{SEED_FUNCTION_TAG}=example_function_name>"
            f"<{SEED_PARAMETER_TAG}=example_parameter>value</{SEED_PARAMETER_TAG}>"
            f"</{SEED_FUNCTION_TAG}></{SEED_TOOL_CALL_TAG}>"
        )
        cli_call = (
            f"<{THINK_TAG}>brief reasoning</{THINK_TAG}>\n"
            f"<{SEED_TOOL_CALL_TAG}><{SEED_FUNCTION_TAG}=execute_cli>"
            f"<{SEED_PARAMETER_TAG}=command>cli-anything-APP --json ...</{SEED_PARAMETER_TAG}>"
            f"</{SEED_FUNCTION_TAG}></{SEED_TOOL_CALL_TAG}>"
        )
        finished_call = (
            f"<{THINK_TAG}>brief completion check</{THINK_TAG}>\n"
            f"<{SEED_TOOL_CALL_TAG}><{SEED_FUNCTION_TAG}={FINISH_WORD}>"
            f"<{SEED_PARAMETER_TAG}=content>Task completed.</{SEED_PARAMETER_TAG}>"
            f"</{SEED_FUNCTION_TAG}></{SEED_TOOL_CALL_TAG}>"
        )
        return (
            "## Function Definition\n\n"
            "- You have access to the following functions:\n"
            f"{schemas_text}\n\n"
            "## Seed XML Action Protocol\n"
            "Use Seed's XML function protocol, not Markdown code fences, a JSON function call, or a terminal command in prose. "
            "The action-bearing part of every reply must use these literal private tag names:\n"
            f"{xml_call}\n\n"
            "For execute_cli, the command is the value of its command parameter. This is an XML function call, "
            "not text for a terminal window. The example command is only a shape: replace it with one complete "
            "command from the directory below.\n"
            f"{cli_call}\n\n"
            "CLI mode rules:\n"
            "- execute_cli runs exactly one complete shell command inside the VM. It is a separate function, not GUI typing.\n"
            "- Registry names in the directory below are metadata only. Never call a registry name as a shell executable; call the complete command form shown in its usage.\n"
            "- Never open a terminal or type shell commands through the GUI type function. Use execute_cli for every shell command.\n"
            f"- {strict_rule}\n"
            "- Read the next-turn rc, output, and error from execute_cli before choosing the next step. If rc is nonzero, change the command based on the error instead of blindly repeating it.\n"
            "- A wait function is allowed only while the screenshot visibly shows an application splash or loading state. After a command result, do not use wait, empty text, or an unchanged command when there was no progress.\n"
            "- execute_cli must be the only function in its response; do not mix it with GUI functions.\n"
            "- Do not use a bare <wait>, <function=...>, or FunctionCallBegin format. Use the Seed XML protocol above.\n"
            "- When the task is complete, do not reply with a prose summary. Emit this exact finished function shape:\n"
            f"{finished_call}\n"
            f"\n{render_cli_tool_directory(self.cli_tools)}\n"
            + (f"{extra_hints}\n" if extra_hints else "")
            + "\nBefore replying, emit exactly one valid Seed XML function call with the required parameters. "
            "Function calls must use the exact function and parameter tag names above."
        )

    def _cli_result_content(self, image_index: int) -> List[Dict[str, Any]]:
        content: List[Dict[str, Any]] = []
        previous_action_index = image_index - 1
        if self.use_cli and previous_action_index in self.cli_results:
            content.append({
                "type": "text",
                "text": f"Previous execute_cli result (step {previous_action_index + 1}): {self.cli_results[previous_action_index]}",
            })
        screenshot = self.observations[image_index]["screenshot"]
        content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{screenshot}"}})
        return content

    def _append_history_messages(self, messages: List[Dict[str, Any]]) -> None:
        total_responses = len(self.history_responses)
        first_history_index = max(0, total_responses - self.history_n)
        for history_index in range(first_history_index, total_responses):
            messages.append({
                "role": "tool",
                "content": self._cli_result_content(history_index),
                "tool_call_id": "1",
            })
            thought, content = _extract_response_parts(self.history_responses[history_index])
            messages.append({
                "role": "assistant",
                "content": content,
                "reasoning_content": thought,
            })
        messages.append({
            "role": "tool",
            "content": self._cli_result_content(len(self.observations) - 1),
            "tool_call_id": "1",
        })


    def inference_with_thinking(self, messages):
        api_key = self.api_key
        api_url = self.base_url
        headers = {
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json'
        }
        data = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "top_p": self.top_p,
            "temperature": self.temperature,
            "reasoning_effort": "high"
        }
        
        self._begin_token_request()
        recorded = False
        try:
            response = requests.post(
                api_url, headers=headers, json=data, timeout=self.request_timeout
            )
            payload = response.json()
            recorded = self._record_usage(payload.get("usage"))
            if response.status_code != 200:
                raise RuntimeError(f"Request failed with status code {response.status_code}: {response.text}")
            message = payload["choices"][0]["message"]
            if isinstance(message, dict):
                return message.get("content", "")
            return str(message)
        except Exception as exc:
            self._finish_token_request(recorded, exc)
            raise
        else:
            self._finish_token_request(recorded)
    
    def inference_with_thinking_ark(self, openai_messages):
        if Ark is None:
            raise RuntimeError("volcenginesdkarkruntime is required to call Seed through Ark")
        if not self.api_key or not self.base_url:
            raise RuntimeError("DOUBAO_API_KEY and DOUBAO_API_URL (or constructor values) are required")

        vlm = Ark(
            base_url=self.base_url,
            api_key=self.api_key,
            timeout=self.request_timeout,
            # request_prediction owns the three bounded retries, so avoid
            # multiplying the SDK's default retry window for a streamed call.
            max_retries=0,
        )
        request = {
            "model": self.model,
            "stream": True,
            "stream_options": {"include_usage": True},
            "messages": openai_messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "top_p": self.top_p,
        }
        if self.use_thinking:
            request["reasoning_effort"] = "high"

        self._begin_token_request()
        recorded = False
        try:
            completion = vlm.chat.completions.create(**request)
            reasoning_content = ""
            content = ""
            native_tool_calls: Dict[int, Dict[str, Any]] = {}
            for chunk in completion:
                usage = getattr(chunk, "usage", None)
                if usage is not None and not recorded:
                    recorded = self._record_usage(usage)
                choices = getattr(chunk, "choices", None)
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                if delta is None:
                    continue
                reasoning_delta = getattr(delta, "reasoning_content", None)
                content_delta = getattr(delta, "content", None)
                if reasoning_delta:
                    reasoning_content += str(reasoning_delta)
                if content_delta:
                    content += str(content_delta)
                native_delta_calls = _field(delta, "tool_calls")
                if native_delta_calls is None:
                    native_delta_calls = _field(delta, "function_call")
                if native_delta_calls is not None and not isinstance(native_delta_calls, (list, tuple)):
                    native_delta_calls = [native_delta_calls]
                _append_native_tool_call_deltas(native_tool_calls, native_delta_calls)
            if not content:
                # Some Ark deployments expose an otherwise valid action in a
                # native delta field even though this agent uses Seed XML.
                # Convert it to inert text for the normal parser; execution
                # still happens only through the rollout VM adapter.
                content = _native_tool_deltas_to_seed_content(native_tool_calls)
            return f"<{THINK_TAG}>{reasoning_content}</{THINK_TAG}>{content}"
        except Exception as exc:
            self._finish_token_request(recorded, exc)
            raise
        else:
            self._finish_token_request(recorded)

    def inference_without_thinking(self, messages):
        api_key = self.api_key
        api_url = self.base_url
        headers = {
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json'
        }
        data = {
            "model": self.model,
            "messages": messages,
            "thinking": {"type": "disabled"},
            "max_tokens": self.max_tokens,
            "top_p": self.top_p,
            "temperature": self.temperature,
        }
        
        self._begin_token_request()
        recorded = False
        try:
            response = requests.post(
                api_url, headers=headers, json=data, timeout=self.request_timeout
            )
            payload = response.json()
            recorded = self._record_usage(payload.get("usage"))
            if response.status_code != 200:
                raise RuntimeError(f"Request failed with status code {response.status_code}: {response.text}")
            return payload["choices"][0]["message"].get("content", "")
        except Exception as exc:
            self._finish_token_request(recorded, exc)
            raise
        else:
            self._finish_token_request(recorded)

    def predict(
        self, task_instruction: str, obs: dict, **kwargs: Any
    ) -> Tuple[Union[str, Dict, None], List[str], Dict[str, Any]]:
        """Predict the next action based on the current observation."""

        if self.use_cli and kwargs.get("cli_result") is not None:
            result = kwargs["cli_result"]
            if isinstance(result, (dict, list)):
                result = json.dumps(result, ensure_ascii=False)
            result_index = len(self.actions) - 1 if self.actions else 0
            self.cli_results[result_index] = str(result)

        self.task_instruction = task_instruction
        if not self.use_cli:
            self.task_instruction += "\nThe sudo password is osworld-public-evaluation"
        
        assert len(self.observations) == len(self.actions) and len(self.actions) == len(
            self.thoughts
        ), "The number of observations and actions should be the same."

        # Convert binary screenshot to base64 if needed
        screenshot = obs["screenshot"]
        if isinstance(screenshot, bytes):
            screenshot = base64.b64encode(screenshot).decode('utf-8')
        
        # 获取宽度和高度
        image = Image.open(io.BytesIO(obs["screenshot"]))
        width, height = image.size
        if self.resize_image:
            resized_image = image.resize(
                (
                    self.resized_image_width,
                    self.resized_image_height,
                )
            )
            image_bytes_io = io.BytesIO()  # 创建一个 BytesIO 对象
            resized_image.save(image_bytes_io, format="PNG")  # 将图像保存到 BytesIO 中，指定格式（如 PNG）
            image_bytes = image_bytes_io.getvalue()  # 获取字节数据
            screenshot = base64.b64encode(image_bytes).decode('utf-8')
            
        self.history_images.append(screenshot)
        
        self.observations.append(
            {"screenshot": screenshot, "accessibility_tree": None}
        )
        
        if len(self.history_images) > self.history_n:
            self.history_images = self.history_images[-self.history_n:]
        
        images = self.history_images
        
        messages = [
            {
                "role": "system",
                "content": self.system_prompt
            },
            {
                "role": "system",
                "content": '''## Function Definition\n\n- You have access to the following functions:\n{"type": "function", "name": "call_user", "parameters": {"type": "object", "properties": {"content": {"type": "string", "description": "Message or information displayed to the user to request their input, feedback, or guidance."}}, "required": []}, "description": "This function is used to interact with the user by displaying a message and requesting their input, feedback, or guidance."}\n{"type": "function", "name": "click", "parameters": {"type": "object", "properties": {"point": {"type": "string", "description": "Click coordinates. The format is: <point>x y</point>"}}, "required": ["point"]}, "description": "Mouse left single click action."}\n{"type": "function", "name": "drag", "parameters": {"type": "object", "properties": {"start_point": {"type": "string", "description": "Drag start point. The format is: <point>x y</point>"}, "end_point": {"type": "string", "description": "Drag end point. The format is: <point>x y</point>"}}, "required": ["start_point", "end_point"]}, "description": "Mouse left button drag action."}\n{"type": "function", "name": "finished", "parameters": {"type": "object", "properties": {"content": {"type": "string", "description": "Provide the final answer or response to complete the task."}}, "required": []}, "description": "This function is used to indicate the completion of a task by providing the final answer or response."}\n{"type": "function", "name": "hotkey", "parameters": {"type": "object", "properties": {"key": {"type": "string", "description": "Hotkeys you want to press. Split keys with a space and use lowercase."}}, "required": ["key"]}, "description": "Press hotkey."}\n{"type": "function", "function": {"name": "infeasible", "parameters": {"type": "object", "properties": {"content": {"type": "string", "description": "Message or information displayed to the user to explain why the current task is infeasible."}}, "required": ["content"]}, "description": "This function is used to indicate that the current task is infeasible thus agent ends the task."}\n{"type": "function", "name": "left_double", "parameters": {"type": "object", "properties": {"point": {"type": "string", "description": "Click coordinates. The format is: <point>x y</point>"}}, "required": ["point"]}, "description": "Mouse left double click action."}\n{"type": "function", "name": "right_single", "parameters": {"type": "object", "properties": {"point": {"type": "string", "description": "Click coordinates. The format is: <point>x y</point>"}}, "required": ["point"]}, "description": "Mouse right single click action."}\n{"type": "function", "name": "scroll", "parameters": {"type": "object", "properties": {"point": {"type": "string", "description": "Scroll start position. If not specified, default to execute on the current mouse position. The format is: <point>x y</point>"}, "direction": {"type": "string", "description": "Scroll direction.", "enum": ["up", "down", "left", "right"]}}, "required": ["direction", "point"]}, "description": "Scroll action."}\n{"type": "function", "name": "type", "parameters": {"type": "object", "properties": {"content": {"type": "string", "description": "Type content. If you want to submit your input, use \\n at the end of content."}}, "required": ["content"]}, "description": "Type content."}\n{"type": "function", "name": "wait", "parameters": {"type": "object", "properties": {"time": {"type": "integer", "description": "Wait time in seconds."}}, "required": []}, "description": "Wait for a while."}\n\n- To call a function, use the following structure without any suffix:\n\n<think_never_used_51bce0c785ca2f68081bfa7d91973934> reasoning process </think_never_used_51bce0c785ca2f68081bfa7d91973934>\n<seed:tool_call_never_used_51bce0c785ca2f68081bfa7d91973934><function_never_used_51bce0c785ca2f68081bfa7d91973934=example_function_name><parameter_never_used_51bce0c785ca2f68081bfa7d91973934=example_parameter_1>value_1</parameter_never_used_51bce0c785ca2f68081bfa7d91973934><parameter_never_used_51bce0c785ca2f68081bfa7d91973934=example_parameter_2>\nThis is the value for the second parameter\nthat can span\nmultiple lines\n</parameter_never_used_51bce0c785ca2f68081bfa7d91973934></function_never_used_51bce0c785ca2f68081bfa7d91973934></seed:tool_call_never_used_51bce0c785ca2f68081bfa7d91973934>\n\n## Important Notes\n- Function calls must begin with <function_never_used_51bce0c785ca2f68081bfa7d91973934= and end with </function_never_used_51bce0c785ca2f68081bfa7d91973934>.\n- All required parameters must be explicitly provided.\n\n## Additional Notes\n- You can execute multiple actions within a single tool call. For example:\n<seed:tool_call_never_used_51bce0c785ca2f68081bfa7d91973934><function_never_used_51bce0c785ca2f68081bfa7d91973934=example_function_1><parameter_never_used_51bce0c785ca2f68081bfa7d91973934=example_parameter_1>value_1</parameter_never_used_51bce0c785ca2f68081bfa7d91973934><parameter_never_used_51bce0c785ca2f68081bfa7d91973934=example_parameter_2>\nThis is the value for the second parameter\nthat can span\nmultiple lines\n</parameter_never_used_51bce0c785ca2f68081bfa7d91973934></function_never_used_51bce0c785ca2f68081bfa7d91973934><function_never_used_51bce0c785ca2f68081bfa7d91973934=example_function_2><parameter_never_used_51bce0c785ca2f68081bfa7d91973934=example_parameter_3>value_4</parameter_never_used_51bce0c785ca2f68081bfa7d91973934></function_never_used_51bce0c785ca2f68081bfa7d91973934></seed:tool_call_never_used_51bce0c785ca2f68081bfa7d91973934>\n- 当你判断任务请求是无法执行的时候，你应该调用Infeasible工具结束任务并解释原因。\n            判断标准：当一个请求符合以下任何一条标准时，应被归类为“无法执行”。\n            1. 技术/物理层面的矛盾： 指令本身包含逻辑上或物理上无法实现的要求。\n            2. 工具/功能错配： 指令要求在一个软件中执行另一个软件的功能，或者执行该软件根本不具备的功能。\n            3. 超出操作边界/范围： 指令要求执行的操作超出了当前用户会话、权限或应用程序的逻辑边界，涉及未告知的隐私信息或者未授权的操作。\n            4. 依赖隐性知识或外部条件： 任务的完成依赖于Agent无法获取的外部硬件、物理环境、未声明的插件/扩展、或特定的文件/数据。\n\n            输出指令：\n            如果请求被判断为“无法执行”，你应该向用户解释为什么这个任务超出了你的能力范围（例如，指出它需要直接操作某个硬件），并尽可能提供一个指导性的替代方案，让用户可以自己完成该任务。\n            你应该非常非常谨慎地使用Infeasible工具，因为它会直接结束任务并降低用户体验。所以非必要的时候，你不应该调用Infeasible工具，尽量以finish工具结束任务并向用户提示原因就好。'''
            },
            {
                "role": "user",
                "content": self.task_instruction
            }
        ]

        if self.use_cli:
            messages[1]["content"] = self._build_cli_function_prompt()
        
        image_num = 0
        if len(self.history_responses) > 0:
            for history_idx, history_response in enumerate(self.history_responses):
                # send at most history_n images to the model
                if history_idx + self.history_n > len(self.history_responses):
                    messages.append({
                        "role": "tool",
                        "content": [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{images[image_num]}"}}],
                        "tool_call_id": "1"
                    })
                    image_num += 1
                    
                messages.append({
                    "role": "assistant",
                    "content": history_response.split("</think_never_used_51bce0c785ca2f68081bfa7d91973934>")[-1],
                    "reasoning_content": history_response.split("</think_never_used_51bce0c785ca2f68081bfa7d91973934>")[0].replace("<think_never_used_51bce0c785ca2f68081bfa7d91973934>", "")
                })
            messages.append({
                "role": "tool",
                "content": [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{images[image_num]}"}}],
                "tool_call_id": "1"
            })
            image_num += 1
        else:
            messages.append({
                "role": "tool",
                "content": [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{images[image_num]}"}}],
                "tool_call_id": "1"
            })
            image_num += 1

        if self.use_cli:
            # Preserve Seed's GUI history layout outside CLI mode. In CLI mode,
            # attach each command result to the screenshot observed after it.
            messages = messages[:3]
            self._append_history_messages(messages)

        messages = modify_conversations(messages)
        def request_prediction(request_messages: List[Dict[str, Any]]) -> str:
            try_times = 3
            while try_times > 0:
                try:
                    last_role = (
                        request_messages[-1].get("role", "unknown")
                        if isinstance(request_messages[-1], dict) else "unknown"
                    )
                    logger.info(f"Seed request: {len(request_messages)} messages; last role={last_role}")
                    result = self.inference_func(request_messages)
                    if isinstance(result, str):
                        return result
                    if isinstance(result, dict):
                        return str(result.get("content", ""))
                    return str(result or "")
                except Exception as exc:
                    logger.warning(f"Seed request failed ({try_times - 1} retries remaining): {exc}")
                    try_times -= 1
            raise RuntimeError("Seed client failed after three attempts")

        action_repair_attempts = 1
        parse_error = ""
        while True:
            self.last_messages_raw = copy.deepcopy(messages)
            self.last_messages = self.pretty_print_messages(copy.deepcopy(messages))
            prediction = request_prediction(messages)
            thought, content = _extract_response_parts(prediction)
            try:
                parsed_responses = parse_seed_xml_actions(
                    prediction,
                    use_cli=self.use_cli,
                    tools=self.cli_tools,
                )
                if parsed_responses:
                    break
                parse_error = "The reply did not contain a valid executable Seed function call."
            except Exception as exc:
                parse_error = str(exc)

            # Ark Seed sometimes emits a plain completion sentence after valid
            # CLI actions instead of its private XML finished function. Treat
            # only that narrow terminal case as the equivalent finished action.
            if self.actions and _is_explicit_completion_summary(content):
                parsed_responses = [{"function": FINISH_WORD, "parameters": {"content": content}}]
                logger.info("Seed completion fallback accepted a natural-language completion summary")
                break

            if action_repair_attempts <= 0:
                logger.warning(f"Seed action parsing failed after repair: {parse_error}")
                self.history_responses.append(prediction)
                self.thoughts.append(thought)
                self.actions.append([])
                info_dict = {
                    "action": "Invalid Seed action; terminate as failure.",
                    "raw_action": [],
                    "thought": thought,
                    "parse_error": parse_error,
                }
                return prediction, ["FAIL"], info_dict

            action_repair_attempts -= 1
            repair_messages = copy.deepcopy(messages)
            repair_messages.append({
                "role": "assistant",
                "content": content,
                "reasoning_content": thought,
            })
            repair_messages.append({
                "role": "user",
                "content": (
                    "Your previous reply did not contain a valid executable Seed XML action. "
                    f"Parser feedback: {parse_error} "
                    "Reply again with exactly one Seed XML function call using the private "
                    "seed:tool_call, function, and parameter tags from the system prompt."
                ),
            })
            messages = modify_conversations(repair_messages)

        self.history_responses.append(prediction)
        info_dict: Dict[str, Any] = {"action": "", "raw_action": [], "thought": thought}
        self.thoughts.append(thought)
        info_dict["raw_action"] = copy.deepcopy(parsed_responses)
        info_dict["action"] = "; ".join(
            action["function"] + (
                f"({action['parameters'].get('command', '')})" if action["function"] == "execute_cli" else ""
            )
            for action in parsed_responses
        )
        actions: List[str] = []
        for parsed_xml_action in parsed_responses:
            parsed_response = {
                "action_type": parsed_xml_action["function"],
                "action_inputs": parsed_xml_action["parameters"],
            }
            action_type = parsed_response["action_type"]

            if action_type == FINISH_WORD:
                self.actions.append(actions)
                return prediction, ["DONE"], info_dict
            if action_type == WAIT_WORD:
                self.actions.append(actions)
                return prediction, ["WAIT"], info_dict
            if action_type in {ENV_FAIL_WORD, CALL_USER, INFEASIBLE}:
                self.actions.append(actions)
                return prediction, ["FAIL"], info_dict
            if action_type == "execute_cli":
                command = parsed_response["action_inputs"]["command"]
                actions.append(f"__CLI__:{command}")
                continue

            try:
                actions.append(
                    _gui_to_pyautogui(parsed_response, height, width, self.input_swap)
                )
            except Exception as exc:
                logger.warning(f"Seed GUI action conversion failed: {exc}")
                self.actions.append([])
                info_dict["action"] = "Invalid Seed GUI action; terminate as failure."
                info_dict["parse_error"] = str(exc)
                return prediction, ["FAIL"], info_dict

        self.actions.append(actions)
        return prediction, actions, info_dict
