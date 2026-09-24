import base64
import json
import logging
import os
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple, Union

from openai import OpenAI


logger = logging.getLogger("desktopenv.agent")

EXECUTE_CLI_TOOL = {
    "type": "function",
    "name": "execute_cli",
    "description": (
        "Run one command-line command inside the desktop VM when the task "
        "explicitly provides an available CLI tool or binary path. Call this "
        "tool once per CLI operation; do not combine commands with shell "
        "operators such as &&, ||, ;, or pipes."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": (
                    "A single full shell command to run inside the VM. Do not "
                    "chain multiple commands with &&, ||, ;, or pipes."
                ),
            },
        },
        "required": ["command"],
        "additionalProperties": False,
    },
    "strict": True,
}

COMPLETE_TASK_TOOL = {
    "type": "function",
    "name": "complete_task",
    "description": (
        "End the episode only after all requested task changes have been "
        "completed and verified. Do not call this after a failed CLI command."
    ),
    "parameters": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "strict": True,
}


def _build_execute_cli_tool(cli_tools: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    tool = json.loads(json.dumps(EXECUTE_CLI_TOOL))
    if cli_tools:
        lines = []
        for item in cli_tools:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            usage = item.get("usage")
            desc = item.get("description", "")
            if isinstance(name, str) and name:
                detail = f"- Catalog name {name} (metadata only; never run this name as a shell command)"
                if isinstance(desc, str) and desc:
                    detail += f": {desc}"
                if isinstance(usage, str) and usage:
                    detail += f" | Run exactly: {usage}"
                lines.append(detail)
        if lines:
            tool["description"] += "\n\nAvailable CLI tools for this task:\n" + "\n".join(lines)
            tool["parameters"]["properties"]["command"]["description"] = (
                "A single full shell command to run inside the VM. Use one of "
                "the available CLI tools and the task-provided file paths. Do "
                "not chain multiple commands with &&, ||, ;, or pipes."
            )
    return tool

OPERATOR_PROMPT = """

Here are some helpful tips:
- You are operating an {PLATFORM} desktop with internet access.
- My computer password is "{CLIENT_PASSWORD}" when sudo is needed.
- The current date is {CURRENT_DATE}.
- The home directory is "{HOME_DIR}".
- Stick to the website or application already opened for the task when possible.
- Prefer Chrome over Firefox/Chromium unless the task says otherwise.
- You can act without asking for confirmation.
- If content may be off-screen, scroll or zoom out before deciding it is unavailable.
- When possible, bundle multiple GUI actions into one computer-use turn.
- If the task is infeasible because of missing apps, permissions, contradictory requirements, or other hard blockers, output exactly "[INFEASIBLE]".
- When the execute_cli tool is available, you may use it for precise file-based operations.
- CLI tools return structured JSON in cli_output. Check returncode (0 = success).
- A current desktop screenshot is attached automatically on every turn. Do not use
  a screenshot or wait computer action; choose a GUI action or execute_cli instead.
- Do not answer with text-only planning. Each turn must either call execute_cli or use the computer tool to make progress in the VM.
"""


class Action:
    """Minimal wrapper matching the existing OpenAI CUA agent contract."""

    def __init__(self, raw_action: Union[Dict[str, Any], str], action_space: str):
        self._action_space = None
        self._action = None
        self.action_space = action_space
        self.action = raw_action

    @property
    def action(self) -> Any:
        return self._action

    @property
    def action_space(self) -> str:
        return self._action_space

    @action_space.setter
    def action_space(self, value: str) -> None:
        if value != "pyautogui":
            raise ValueError("GPT54Agent only supports pyautogui actions")
        self._action_space = value

    @action.setter
    def action(self, value: Union[Dict[str, Any], str]) -> None:
        if value in (None, ""):
            raise ValueError("action cannot be empty")
        self._action = value

    def get_action(self) -> Any:
        return self._action


class Timer:
    def __enter__(self):
        self.start = time.time()
        return self

    def __exit__(self, *args):
        self.duration = time.time() - self.start


class StepError(Exception):
    pass


def encode_image(image_content: bytes) -> str:
    return base64.b64encode(image_content).decode("utf-8")


def _model_dump(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if isinstance(value, list):
        return [_model_dump(item) for item in value]
    if isinstance(value, dict):
        return {key: _model_dump(item) for key, item in value.items()}
    return value


def _preview_text(text: str, limit: int = 120) -> str:
    sanitized = text.replace("\n", "\\n")
    if len(sanitized) <= limit:
        return sanitized
    return sanitized[:limit] + "..."


def _get_field(value: Any, field: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(field, default)
    return getattr(value, field, default)


def _sanitize_for_log(value: Any) -> Any:
    """Strip oversized payloads like base64 screenshots before logging."""
    value = _model_dump(value)
    if isinstance(value, dict):
        sanitized = {}
        for key, item in value.items():
            if key == "image_url" and isinstance(item, str) and item.startswith("data:image/"):
                sanitized[key] = "<image>"
            else:
                sanitized[key] = _sanitize_for_log(item)
        return sanitized
    if isinstance(value, list):
        return [_sanitize_for_log(item) for item in value]
    return value


class GPT54Agent:
    def __init__(
        self,
        env,
        platform: str = "ubuntu",
        model: str = "gpt-5.4",
        max_tokens: Optional[int] = None,
        top_p: float = 0.9,
        temperature: float = 0.5,
        action_space: str = "pyautogui",
        observation_type: str = "screenshot",
        max_trajectory_length: int = 100,
        a11y_tree_max_tokens: int = 10000,
        client_password: str = "",
        provider_name: str = "aws",
        screen_width: int = 1920,
        screen_height: int = 1080,
        sleep_after_execution: float = 0.0,
        reasoning_effort: str = "xhigh",
        stateful_responses: bool = False,
        cli_step_mode: str = "dict",
        cli_tools: Optional[List[Dict[str, Any]]] = None,
        api_key: str = "",
        base_url: str = "",
    ):
        if action_space != "pyautogui":
            raise ValueError("GPT54Agent only supports pyautogui action space")
        if observation_type != "screenshot":
            raise ValueError("GPT54Agent currently supports screenshot observation only")

        self.env = env
        self.platform = platform
        self.model = model
        self.max_tokens = max_tokens
        self.top_p = top_p
        self.temperature = temperature
        self.action_space = action_space
        self.observation_type = observation_type
        self.max_trajectory_length = max_trajectory_length
        self.a11y_tree_max_tokens = a11y_tree_max_tokens
        self.screen_width = screen_width
        self.screen_height = screen_height
        self.sleep_after_execution = sleep_after_execution
        self.reasoning_effort = reasoning_effort
        self.stateful_responses = stateful_responses
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self.base_url = base_url or os.getenv("OPENAI_BASE_URL", "")
        if cli_step_mode not in {"dict", "sentinel"}:
            raise ValueError("cli_step_mode must be 'dict' or 'sentinel'")
        self.cli_step_mode = cli_step_mode
        self.client_password = client_password or (
            "osworld-public-evaluation" if provider_name == "aws" else "password"
        )

        # GPT-5.4 GA uses the plain "computer" tool for GUI actions. CLI is
        # exposed as a normal Responses API function tool and routed through
        # the same OSWorld execute_cli path used by the other agents.
        self.cli_tools = cli_tools or []
        self.tools = [
            {"type": "computer"},
            _build_execute_cli_tool(self.cli_tools),
            COMPLETE_TASK_TOOL,
        ]

        self.previous_response_id: Optional[str] = None
        self.pending_input_items: List[Dict[str, Any]] = []
        self.pending_text_context: List[str] = []
        self.recent_cli_results: List[Dict[str, str]] = []
        self.current_batch_call_id: Optional[str] = None
        self.current_batch_expected_outputs = 0
        self._observation_retry_count = 0
        self.token_usage = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "request_count": 0,
            "reported_usage_calls": 0,
            "missing_usage_calls": 0,
            "complete": True,
            "per_request": [],
            "cached_input_tokens": 0,
            "reasoning_output_tokens": 0,
        }

    def _create_response(self, request_input: List[Dict[str, Any]], instructions: str):
        retry_count = 0
        last_error = None
        while retry_count < 5:
            try:
                client = OpenAI(
                    api_key=self.api_key,
                    base_url=self.base_url or None,
                )
                logger.info(
                    "Sending GPT-5.4 request with previous_response_id=%s and %d input item(s)",
                    self.previous_response_id,
                    len(request_input),
                )
                logger.debug("Request input items: %s", _sanitize_for_log(request_input))
                # The gateway's computer tool repeatedly emits screenshot-only
                # calls after an otherwise valid CLI turn.  File-based rollout
                # tasks already expose an app-specific CLI; keep this agent in
                # that executable action space for the whole episode.
                cli_only = bool(self.cli_tools)
                request: Dict[str, Any] = {
                    "model": self.model,
                    "instructions": instructions,
                    "input": request_input,
                    "tools": self.tools[1:] if cli_only else self.tools,
                    "parallel_tool_calls": False,
                    "reasoning": {
                        "effort": self.reasoning_effort,
                        "summary": "concise",
                    },
                    "truncation": "auto",
                }
                if self.max_tokens is not None:
                    request["max_output_tokens"] = self.max_tokens
                if self.stateful_responses and self.previous_response_id:
                    request["previous_response_id"] = self.previous_response_id
                response = client.responses.create(**request)
                response_error = _get_field(_get_field(response, "error", {}), "message")
                if response_error:
                    raise RuntimeError(response_error)
                if _get_field(response, "status") == "failed":
                    raise RuntimeError("Responses API request failed.")
                logger.info("Received GPT-5.4 computer-use response")
                logger.debug("Raw response output: {}", _sanitize_for_log(_get_field(response, "output", [])))
                return response
            except Exception as exc:
                last_error = exc
                retry_count += 1
                logger.error("OpenAI API error on GPT54Agent call: %s", exc)
                time.sleep(min(5, retry_count * 2))
        raise RuntimeError(f"OpenAI API failed too many times: {last_error}")

    def _action_to_dict(self, action: Any) -> Dict[str, Any]:
        if isinstance(action, dict):
            action_type = action.get("type")
            action_args = {k: _model_dump(v) for k, v in action.items() if k != "type"}
            return {"type": action_type, "args": action_args}

        if hasattr(action, "model_dump"):
            raw = action.model_dump()
            action_type = raw.get("type")
            action_args = {k: _model_dump(v) for k, v in raw.items() if k != "type"}
            return {"type": action_type, "args": action_args}

        if hasattr(action, "to_dict"):
            raw = action.to_dict()
            action_type = raw.get("type")
            action_args = {k: _model_dump(v) for k, v in raw.items() if k != "type"}
            return {"type": action_type, "args": action_args}

        action_type = getattr(action, "type", None)
        action_args: Dict[str, Any] = {}
        for attr in dir(action):
            if attr.startswith("_") or attr == "type":
                continue
            try:
                action_args[attr] = _model_dump(getattr(action, attr))
            except Exception:
                continue
        return {"type": action_type, "args": action_args}

    def _convert_drag_path(self, args: Dict[str, Any]) -> Optional[str]:
        path = args.get("path")
        if not path and args.get("from") and args.get("to"):
            path = [args["from"], args["to"]]
        if not path or len(path) < 2:
            return None

        def point_xy(point: Any) -> Tuple[Any, Any]:
            if isinstance(point, (list, tuple)) and len(point) == 2:
                return point[0], point[1]
            if isinstance(point, dict):
                return point.get("x"), point.get("y")
            return getattr(point, "x", None), getattr(point, "y", None)

        first_x, first_y = point_xy(path[0])
        if first_x is None or first_y is None:
            return None

        commands = [f"import pyautogui\npyautogui.moveTo({first_x}, {first_y})"]
        for point in path[1:]:
            x, y = point_xy(point)
            if x is None or y is None:
                return None
            commands.append(f"pyautogui.dragTo({x}, {y}, duration=0.2, button='left')")
        return "\n".join(commands)

    def _typing_strategy(self, text: str) -> str:
        if text == "":
            return "empty"
        if not text.isascii():
            return "clipboard"
        if "\n" in text:
            return "multiline_ascii"
        if text.isascii():
            return "single_line_ascii"
        return "clipboard"

    def _summarize_type_payload(self, text: str) -> Dict[str, Any]:
        return {
            "strategy": self._typing_strategy(text),
            "chars": len(text),
            "lines": len(text.split("\n")) if text else 0,
            "ascii": text.isascii(),
            "trailing_newline": text.endswith("\n"),
            "preview": _preview_text(text),
        }

    def _build_multiline_ascii_type_command(self, text: str) -> str:
        commands = ["import pyautogui"]
        lines = text.split("\n")
        for index, line in enumerate(lines):
            if line:
                commands.append(f"pyautogui.typewrite({repr(line)}, interval=0.03)")
            if index < len(lines) - 1:
                commands.append("pyautogui.press('enter')")
        return "\n".join(commands)

    def _build_clipboard_paste_command(self, text: str, paste_keys: Tuple[str, ...] = ("ctrl", "v")) -> str:
        encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
        keys = ", ".join(repr(key) for key in paste_keys)
        return (
            "import base64, time, pyautogui, pyperclip\n"
            f"_text = base64.b64decode('{encoded}').decode('utf-8')\n"
            "pyperclip.copy(_text)\n"
            "time.sleep(0.1)\n"
            f"pyautogui.hotkey({keys})\n"
            "time.sleep(0.1)"
        )

    def _convert_action_to_pyautogui(self, action_type: str, args: Dict[str, Any]) -> Optional[str]:
        if not action_type:
            return None

        key_mapping = {
            "alt": "alt",
            "arrowdown": "down",
            "arrowleft": "left",
            "arrowright": "right",
            "arrowup": "up",
            "backspace": "backspace",
            "capslock": "capslock",
            "cmd": "command",
            "command": "command",
            "ctrl": "ctrl",
            "delete": "delete",
            "end": "end",
            "enter": "enter",
            "esc": "esc",
            "home": "home",
            "insert": "insert",
            "option": "option",
            "pagedown": "pagedown",
            "pageup": "pageup",
            "shift": "shift",
            "space": "space",
            "super": "super",
            "tab": "tab",
            "win": "win",
        }

        try:
            if action_type == "execute_cli":
                command = args.get("command", "")
                return f"__CLI__:{command}"

            if action_type == "click":
                x = args.get("x")
                y = args.get("y")
                button = args.get("button", "left")
                if x is None or y is None:
                    return None
                if button not in ["left", "middle", "right"]:
                    button = "left"
                return (
                    f"import pyautogui\n"
                    f"pyautogui.moveTo({x}, {y})\n"
                    f"pyautogui.click(button='{button}')"
                )

            if action_type == "double_click":
                x = args.get("x")
                y = args.get("y")
                if x is None or y is None:
                    return None
                return (
                    f"import pyautogui\n"
                    f"pyautogui.moveTo({x}, {y})\n"
                    f"pyautogui.doubleClick()"
                )

            if action_type == "move":
                x = args.get("x")
                y = args.get("y")
                if x is None or y is None:
                    return None
                return f"import pyautogui\npyautogui.moveTo({x}, {y})"

            if action_type == "drag":
                return self._convert_drag_path(args)

            if action_type == "type":
                text = args.get("text", "")
                summary = self._summarize_type_payload(text)
                logger.info("Type action payload: %s", summary)
                if text == "":
                    return "import time\ntime.sleep(0.1)"
                strategy = summary["strategy"]
                if strategy == "multiline_ascii":
                    return self._build_multiline_ascii_type_command(text)
                if strategy == "clipboard":
                    return self._build_clipboard_paste_command(text)
                return f"import pyautogui\npyautogui.typewrite({repr(text)}, interval=0.03)"

            if action_type == "keypress":
                keys = args.get("keys")
                if not keys and args.get("key"):
                    keys = [args.get("key")]
                if not keys:
                    return None
                if not isinstance(keys, (list, tuple)):
                    keys = [keys]
                mapped_keys = []
                for key in keys:
                    normalized = key_mapping.get(str(key).lower(), str(key).lower())
                    mapped_keys.append(normalized)
                keys_str = ", ".join([repr(key) for key in mapped_keys])
                return f"import pyautogui\npyautogui.hotkey({keys_str})"

            if action_type == "scroll":
                x = args.get("x")
                y = args.get("y")
                scroll_x = int(
                    args.get("scroll_x")
                    or args.get("delta_x")
                    or args.get("deltaX")
                    or 0
                )
                scroll_y = int(
                    args.get("scroll_y")
                    or args.get("delta_y")
                    or args.get("deltaY")
                    or 0
                )
                position = f", x={x}, y={y}" if x is not None and y is not None else ""
                if scroll_y:
                    return f"import pyautogui\npyautogui.scroll({scroll_y * -1}{position})"
                if scroll_x:
                    return f"import pyautogui\npyautogui.hscroll({scroll_x * -1}{position})"
                return None

            if action_type == "wait":
                secs = max(0.1, float(args.get("ms", 1000)) / 1000.0)
                return f"import time\ntime.sleep({secs})"

            if action_type == "screenshot":
                # The runner already supplies a fresh screenshot to every stateless
                # Responses call. Handle this request in predict() without spending
                # an OSWorld environment step on a fake sleep action.
                return "__OBSERVATION_REQUEST__"
        except Exception:
            logger.exception("Failed to convert GPT-5.4 computer action: %s", action_type)
            return None

        logger.warning("Unsupported GPT-5.4 computer action: %s", action_type)
        return None

    def _message_text(self, item: Any) -> str:
        content = _get_field(item, "content", [])
        if not content:
            return ""
        if isinstance(content, list):
            parts = []
            for part in content:
                part_type = _get_field(part, "type")
                if part_type == "output_text":
                    parts.append(_get_field(part, "text", ""))
            return "\n".join([part for part in parts if part])
        return str(content)

    def _reasoning_text(self, item: Any) -> str:
        summary = _get_field(item, "summary", [])
        if not summary:
            return ""
        if isinstance(summary, list):
            parts = []
            for part in summary:
                text = _get_field(part, "text", "")
                if text:
                    parts.append(text)
            return "\n".join(parts)
        return str(summary)

    def _function_call_args(self, item: Any) -> Dict[str, Any]:
        arguments = _get_field(item, "arguments", "{}")
        if isinstance(arguments, dict):
            return _model_dump(arguments)
        if not isinstance(arguments, str) or not arguments.strip():
            return {}
        try:
            parsed = json.loads(arguments)
        except json.JSONDecodeError:
            logger.warning("Invalid function_call arguments: %s", arguments)
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def predict(self, instruction: str, obs: Dict[str, Any]) -> List[Any]:
        home_dir = "C:\\Users\\user" if self.platform.lower().startswith("win") else "/home/user"
        instructions = OPERATOR_PROMPT.format(
            CLIENT_PASSWORD=self.client_password,
            CURRENT_DATE=datetime.now().strftime("%A, %B %d, %Y"),
            HOME_DIR=home_dir,
            PLATFORM=self.platform,
        )
        screenshot_b64 = encode_image(obs["screenshot"])

        if self.stateful_responses and self.previous_response_id:
            request_input = list(self.pending_input_items)
            if not request_input:
                request_input = [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "input_text",
                                "text": "Continue from the latest screenshot.",
                            },
                            {
                                "type": "input_image",
                                "image_url": f"data:image/png;base64,{screenshot_b64}",
                                "detail": "original",
                            },
                        ],
                    }
                ]
        else:
            text_parts = [instruction]
            if self.pending_text_context:
                text_parts.append("\n".join(self.pending_text_context[-3:]))
            if self.recent_cli_results:
                history_parts = []
                for index, item in enumerate(self.recent_cli_results[-5:], start=1):
                    output = item.get("output", "")
                    error = item.get("error", "")
                    if len(output) > 2500:
                        output = output[:2500] + "\n... [truncated]"
                    err_display = f"\nerror={error}" if error else ""
                    history_parts.append(
                        "CLI history #{idx}:\n"
                        "command={command}\n"
                        "returncode={returncode}\n"
                        "output={output}{err}".format(
                            idx=index,
                            command=item.get("command", ""),
                            returncode=item.get("returncode", ""),
                            output=output,
                            err=err_display,
                        )
                    )
                text_parts.append(
                    "Recent execute_cli calls and results. Do not repeat a command "
                    "that already returned returncode=0 unless a later result proves "
                    "the requested state is still missing.\n\n"
                    + "\n\n".join(history_parts)
                )
            request_input = [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "\n\n".join(part for part in text_parts if part),
                        },
                        {
                            "type": "input_image",
                            "image_url": f"data:image/png;base64,{screenshot_b64}",
                            "detail": "original",
                        },
                    ],
                }
            ]

        with Timer() as model_timer:
            response = self._create_response(request_input, instructions)

        self.previous_response_id = _get_field(response, "id") if self.stateful_responses else None
        if self.stateful_responses:
            self.pending_input_items = []
        else:
            self.pending_text_context = []

        raw_output = _get_field(response, "output", []) or []
        actions: List[Dict[str, Any]] = []
        responses: List[str] = []
        unsupported_action = False
        infeasible_message = False
        observation_requested = False

        for item in raw_output:
            item_type = _get_field(item, "type")
            if item_type == "message":
                message_text = self._message_text(item)
                if message_text:
                    responses.append(message_text)
                    lower = message_text.lower()
                    if "[infeasible]" in lower or any(
                        token in lower
                        for token in ["infeasible", "unfeasible", "impossible", "cannot be done", "not feasible"]
                    ):
                        infeasible_message = True
            elif item_type == "reasoning":
                reasoning_text = self._reasoning_text(item)
                if reasoning_text:
                    responses.append(reasoning_text)
            elif item_type == "computer_call":
                logger.info("Raw computer_call item: {}", _sanitize_for_log(item))
                raw_actions = _get_field(item, "actions")
                if raw_actions is None:
                    single_action = _get_field(item, "action")
                    raw_actions = [single_action] if single_action is not None else []

                call_id = _get_field(item, "call_id", "")
                pending_checks = _model_dump(_get_field(item, "pending_safety_checks", []))
                raw_actions = list(raw_actions)
                batch_size = len(raw_actions)

                for index, raw_action in enumerate(raw_actions):
                    action_info = self._action_to_dict(raw_action)
                    logger.info(
                        "Raw tool action {}/{} for call_id={}: {}",
                        index + 1,
                        batch_size,
                        call_id,
                        _sanitize_for_log(action_info),
                    )
                    pyautogui_code = self._convert_action_to_pyautogui(
                        action_info["type"],
                        action_info["args"],
                    )
                    if pyautogui_code == "__OBSERVATION_REQUEST__":
                        observation_requested = True
                        continue
                    if not pyautogui_code:
                        unsupported_action = True
                        responses.append(
                            f"Unsupported computer action from model: {action_info['type']}"
                        )
                        continue
                    actions.append(
                        {
                            "action_space": "pyautogui",
                            "action": pyautogui_code,
                            "pending_checks": pending_checks,
                            "call_id": call_id,
                            "batch_index": index,
                            "batch_size": batch_size,
                            "batch_last": index == batch_size - 1,
                            "response_output_type": "computer_call_output",
                        }
                    )
            elif item_type == "function_call":
                name = _get_field(item, "name", "")
                if name == "complete_task":
                    actions.append(
                        {
                            "action_space": "pyautogui",
                            "action": "DONE",
                            "batch_index": 0,
                            "batch_size": 1,
                            "batch_last": True,
                            "response_output_type": "function_call_output",
                        }
                    )
                    continue
                if name != "execute_cli":
                    unsupported_action = True
                    responses.append(f"Unsupported function call from model: {name}")
                    continue

                call_id = _get_field(item, "call_id", "")
                args = self._function_call_args(item)
                command = str(args.get("command", "")).strip()
                if not command:
                    unsupported_action = True
                    responses.append("Unsupported execute_cli function call: empty command")
                    continue
                actions.append(
                    {
                        "action_space": "pyautogui",
                        "action": f"__CLI__:{command}",
                        "call_id": call_id,
                        "batch_index": 0,
                        "batch_size": 1,
                        "batch_last": True,
                        "response_output_type": "function_call_output",
                    }
                )

        state_correct = bool(actions) and not unsupported_action and not infeasible_message
        if unsupported_action:
            actions = []
        retry_observation = False
        if observation_requested and not actions and not unsupported_action:
            if self._observation_retry_count < 2:
                self._observation_retry_count += 1
                self.pending_text_context.append(
                    "The latest desktop screenshot is already attached. Do not request another screenshot; "
                    "now call execute_cli or make a concrete GUI action."
                )
                retry_observation = True
            else:
                raise StepError(
                    "GPT repeatedly requested screenshots without an executable action"
                )
        if not actions:
            item_types = [_get_field(item, "type") for item in raw_output]
            logger.info(
                "GPT54Agent produced no executable actions; output types={}",
                item_types,
            )
            logger.info(
                "GPT54Agent no-action raw output: {}",
                _sanitize_for_log(raw_output),
            )
        else:
            self._observation_retry_count = 0

        usage = _get_field(response, "usage", {}) or {}
        prompt_tokens = int(_get_field(usage, "input_tokens", 0) or 0)
        completion_tokens = int(_get_field(usage, "output_tokens", 0) or 0)
        cached_input_tokens = int(_get_field(usage, "cached_input_tokens", 0) or 0)
        reasoning_output_tokens = int(_get_field(usage, "reasoning_output_tokens", 0) or 0)
        reported = bool(prompt_tokens or completion_tokens or usage)
        self.token_usage["prompt_tokens"] += prompt_tokens
        self.token_usage["completion_tokens"] += completion_tokens
        self.token_usage["total_tokens"] += prompt_tokens + completion_tokens
        self.token_usage["request_count"] += 1
        self.token_usage["reported_usage_calls"] += 1 if reported else 0
        self.token_usage["missing_usage_calls"] += 0 if reported else 1
        self.token_usage["complete"] = self.token_usage["missing_usage_calls"] == 0
        self.token_usage["cached_input_tokens"] += cached_input_tokens
        self.token_usage["reasoning_output_tokens"] += reasoning_output_tokens
        self.token_usage["per_request"].append(
            {
                "input_tokens": prompt_tokens,
                "output_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "cached_input_tokens": cached_input_tokens,
                "reasoning_output_tokens": reasoning_output_tokens,
            }
        )
        if retry_observation:
            return self.predict(instruction, obs)

        predict_info = {
            "model_usage": {
                "model_time": model_timer.duration,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
            "messages": _model_dump(raw_output),
            "response": "\n".join([item for item in responses if item]),
            "state_correct": state_correct,
        }

        logger.info("Model response text: {}", predict_info["response"])
        logger.info("Model returned {} action(s)", len(actions))
        logger.debug("Model raw output messages: {}", _sanitize_for_log(predict_info["messages"]))

        return predict_info, actions

    def reset(self, _logger=None):
        global logger
        logger = _logger if _logger is not None else logging.getLogger("desktopenv.agent")
        self.previous_response_id = None
        self.pending_input_items = []
        self.pending_text_context = []
        self.recent_cli_results = []
        self.current_batch_call_id = None
        self.current_batch_expected_outputs = 0
        self._observation_retry_count = 0
        self.token_usage = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "request_count": 0,
            "reported_usage_calls": 0,
            "missing_usage_calls": 0,
            "complete": True,
            "per_request": [],
            "cached_input_tokens": 0,
            "reasoning_output_tokens": 0,
        }

    def episode_token_usage(self) -> Dict[str, Any]:
        return {
            "request_count": self.token_usage.get("request_count", 0),
            "reported_usage_calls": self.token_usage.get("reported_usage_calls", 0),
            "missing_usage_calls": self.token_usage.get("missing_usage_calls", 0),
            "prompt_tokens": self.token_usage.get("prompt_tokens", 0),
            "completion_tokens": self.token_usage.get("completion_tokens", 0),
            "total_tokens": self.token_usage.get("total_tokens", 0),
            "complete": self.token_usage.get("complete", False),
            "per_request": self.token_usage.get("per_request", []),
        }

    def step(self, action: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        try:
            if not action:
                raise StepError("Empty action received")

            with Timer() as step_timer:
                step_action = Action(action["action"], self.action_space)
                # Route CLI actions separately — __CLI__: sentinel from _convert_action_to_pyautogui
                raw = step_action.get_action()
                if isinstance(raw, str) and raw.startswith("__CLI__:"):
                    command = raw[len("__CLI__:"):]
                    if self.cli_step_mode == "sentinel":
                        obs, reward, terminated, info = self.env.step(
                            raw,
                            self.sleep_after_execution,
                        )
                    else:
                        obs, reward, terminated, info = self.env.step(
                            {"action_type": "execute_cli", "command": command},
                            self.sleep_after_execution,
                        )
                else:
                    obs, reward, terminated, info = self.env.step(
                        raw,
                        self.sleep_after_execution,
                    )

                if action.get("batch_last") and self.stateful_responses:
                    screenshot_base64 = encode_image(obs["screenshot"])
                    if action.get("response_output_type") == "function_call_output":
                        cli_result = {
                            "returncode": info.get("cli_returncode", -1),
                            "output": info.get("cli_output", ""),
                            "error": info.get("cli_error", ""),
                        }
                        output_item = {
                            "type": "function_call_output",
                            "call_id": action.get("call_id", ""),
                            "output": json.dumps(cli_result, ensure_ascii=False),
                        }
                    else:
                        output_item = {
                            "type": "computer_call_output",
                            "call_id": action.get("call_id", ""),
                            "output": {
                                "type": "computer_screenshot",
                                "image_url": f"data:image/png;base64,{screenshot_base64}",
                                "detail": "original",
                            },
                        }
                        pending_checks = action.get("pending_checks") or []
                        if pending_checks:
                            output_item["acknowledged_safety_checks"] = pending_checks
                        # Attach CLI result so model sees it next turn
                        cli_out = info.get("cli_output", "")
                        if cli_out:
                            output_item["cli_result"] = {
                                "output": cli_out,
                                "returncode": info.get("cli_returncode", -1),
                            }
                    self.pending_input_items.append(output_item)
                elif action.get("batch_last") and not self.stateful_responses:
                    cli_out = info.get("cli_output", "")
                    cli_err = info.get("cli_error", "")
                    if cli_out or cli_err:
                        cli_display = cli_out if len(cli_out) <= 3000 else cli_out[:3000] + "\n... [truncated]"
                        err_display = f"\nerror={cli_err}" if cli_err else ""
                        self.recent_cli_results.append(
                            {
                                "command": command,
                                "returncode": str(info.get("cli_returncode", -1)),
                                "output": cli_out,
                                "error": cli_err,
                            }
                        )
                        self.recent_cli_results = self.recent_cli_results[-8:]
                        self.pending_text_context.append(
                            "Previous execute_cli call:\n"
                            f"command={command}\n"
                            f"returncode={info.get('cli_returncode', -1)}\n"
                            f"output={cli_display}{err_display}"
                        )

            return obs, reward, terminated, info, {
                "step_time": step_timer.duration,
                "action": action,
            }
        except Exception as exc:
            logger.exception("GPT54Agent step failed: %s", exc)
            raise StepError(f"Failed to execute step: {exc}")
