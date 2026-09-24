import json
from datetime import datetime
from typing import Dict, List, Optional


BASE_ACTION_DESCRIPTION_PROMPT = """
* `key`: Performs key down presses on the arguments passed in order, then performs key releases in reverse order.
* `key_down`: Press and hold a single key without releasing it. Use together with `key_up` for multi-action keyboard sequences.
* `key_up`: Release a previously held single key. Use together with `key_down` for multi-action keyboard sequences.
* `type`: Type a string of text on the keyboard.
* `mouse_move`: Move the cursor to a specified (x, y) pixel coordinate on the screen.
* `left_click`: Click the left mouse button at a specified (x, y) pixel coordinate on the screen. Optional `text` parameter can specify modifier keys (e.g., "ctrl", "shift", "ctrl+shift") that will be held during the click.
* `left_click_drag`: Click and drag the cursor to a specified (x, y) coordinate.
* `right_click`: Click the right mouse button at a specified (x, y) pixel coordinate on the screen. Optional `text` parameter can specify modifier keys that will be held during the click.
* `double_click`: Double-click the left mouse button at a specified (x, y) pixel coordinate on the screen. Optional `text` parameter can specify modifier keys that will be held during the click.
* `triple_click`: Triple-click the left mouse button at a specified (x, y) pixel coordinate on the screen (simulated as double-click since it's the closest action). Optional `text` parameter can specify modifier keys that will be held during the click.
* `scroll`: Performs a scroll of the mouse scroll wheel. Optional `text` parameter can specify a modifier key (e.g., "shift", "ctrl") that will be held during scrolling.
* `hscroll`: Performs a horizontal scroll (mapped to regular scroll). Optional `text` parameter can specify a modifier key that will be held during scrolling.
* `wait`: Wait specified seconds for the change to happen.
* `terminate`: Terminate the current task and report its completion status.
* `answer`: Answer a question."""


CLI_ACTION_DESCRIPTION = "* `execute_cli`: Execute a complete shell command inside the VM. Use only when CLI is enabled and command-line interaction is more direct than GUI interaction."

CLI_DISCOVERY_AND_RECOVERY_GUIDANCE = [
    "Use CLI as a real shell for inspection, search, verification, and minimal edits.",
    "When listed CLI tools can inspect or edit the active file directly, prefer `execute_cli` over GUI menus, file pickers, or opening another application.",
    "After a CLI command creates or opens the target project file successfully, keep using the listed CLI commands with that same project path for any later edit, save, export, or verification that the registry covers.",
    "Do not run a registry tool name by itself as a shell command; use the concrete command form shown in the supported command forms.",
    "Before editing, first locate the relevant file or directory with commands such as `pwd`, `ls`, `find`, `grep`, or `cat`; do not guess task-specific paths.",
    "Only edit a file after its path or parent directory has been confirmed.",
    "If a command fails, use the return code and stderr to recover: `rc=127` means the command does not exist, and `No such file or directory` means the path is wrong.",
    "Do not repeat the exact same failed command unchanged; inspect directories, search for the target, or switch to a valid shell/application command.",
    "After editing, verify the result with `cat`, `grep`, `ls`, or the relevant application CLI.",
]

CLI_PATH_DISCOVERY_PROMPT = (
    "Path discovery rule: before reading or editing a task file, verify its real path. "
    "If a path returns `No such file or directory`, the next CLI command must inspect or search, "
    "for example `ls /home/user/Desktop`, `find /home/user -iname '*keyword*'`, "
    "or `find /home/user -name settings.json`; do not repeat the same failed command unchanged."
)

VSCODE_PATH_PRIOR_PROMPT = (
    "VS Code path prior: common VS Code user configuration files are under "
    "`/home/user/.config/Code/User/`, especially `settings.json` and `keybindings.json`. "
    "Workspace settings may be under a project's `.vscode/settings.json`. "
    "Check these known locations directly when the task is about VS Code settings or keybindings, "
    "and verify the file before editing."
)


INTERNAL_ACTION_DESCRIPTION_PROMPT = """
* `key`: Performs key down presses on the arguments passed in order, then performs key releases in reverse order.
* `key_down`: Press and hold a single key without releasing it.
* `key_up`: Release a previously held single key.
* `left_mouse_down`: Press and hold the left mouse button.
* `left_mouse_up`: Release the left mouse button.
* `type`: Type a string of text on the keyboard.
* `mouse_move`: Move the cursor to a specified (x, y) pixel coordinate on the screen.
* `left_click`: Click the left mouse button.
* `left_click_drag`: Click and drag the cursor to a specified (x, y) pixel coordinate on the screen.
* `right_click`: Click the right mouse button.
* `double_click`: Double-click the left mouse button.
* `triple_click`: Triple-click the left mouse button.
* `scroll`: Performs a scroll of the mouse scroll wheel.
* `hscroll`: Performs a horizontal scroll.
* `screenshot`: Capture a new screenshot of the current screen.
* `wait`: Wait specified seconds for the change to happen.
* `terminate`: Terminate the current task and report its completion status.
* `call_user`: Ask user for information or confirmation.
""".strip()


def _inline_sync_hint(cli_gui_sync_hint: str = "") -> str:
    hint = (cli_gui_sync_hint or "").strip()
    if not hint:
        return ""
    return " " + " ".join(hint.split())


def render_cli_command_description(
    tools: Optional[List[dict]] = None,
    cli_gui_sync_hint: str = "",
) -> str:
    lines = [
        "Required only by `action=execute_cli`; the complete shell command to run inside the VM.",
        "`execute_cli` is the command-line action in this same `computer_use` function. Use it when command-line interaction is more direct than GUI interaction.",
        "CLI execution returns environment feedback in later `<tool_response>` user messages, next to the screenshot observed after the command.",
        *CLI_DISCOVERY_AND_RECOVERY_GUIDANCE,
    ]
    if tools is None:
        return " ".join(lines) + _inline_sync_hint(cli_gui_sync_hint)
    if not tools:
        return "\n".join(lines) + _inline_sync_hint(cli_gui_sync_hint)
    lines.append("Supported command forms:")
    for tool in tools:
        usage = str(tool.get("usage", "")).strip()
        description = str(tool.get("description", "")).strip()
        name = str(tool.get("name", "")).strip()
        if usage and description:
            prefix = f"{name} -> " if name else ""
            lines.append(f"- {prefix}{usage}: {description}")
        elif usage:
            prefix = f"{name} -> " if name else ""
            lines.append(f"- {prefix}{usage}")
        elif name and description:
            lines.append(f"- {name}: {description}")
    return "\n".join(lines) + _inline_sync_hint(cli_gui_sync_hint)


def render_base_action_description(*, use_cli: bool = False) -> str:
    if not use_cli:
        return BASE_ACTION_DESCRIPTION_PROMPT
    return BASE_ACTION_DESCRIPTION_PROMPT + "\n" + CLI_ACTION_DESCRIPTION


def action_enum(*, base: bool, use_cli: bool = False) -> List[str]:
    actions = [
        "key",
        "key_down",
        "key_up",
        "type",
        "mouse_move",
        "left_click",
        "left_click_drag",
        "right_click",
        "double_click",
        "triple_click",
        "scroll",
        "hscroll",
        "wait",
        "terminate",
    ]
    if base:
        actions.append("answer")
    else:
        actions = actions[:3] + ["left_mouse_down", "left_mouse_up"] + actions[3:]
        actions.extend(["screenshot", "call_user"])
    if use_cli and "execute_cli" not in actions:
        actions.insert(0, "execute_cli")
    return actions


def maybe_add_command_parameter(
    properties: Dict,
    *,
    use_cli: bool,
    cli_tools: Optional[List[dict]],
    cli_gui_sync_hint: str = "",
) -> None:
    if not use_cli:
        return
    properties["command"] = {
        "type": "string",
        "description": render_cli_command_description(cli_tools, cli_gui_sync_hint),
    }


def build_description_prompt(
    processed_width: int,
    processed_height: int,
    coordinate_type: str,
    *,
    use_cli: bool = False,
    cli_tools: Optional[List[dict]] = None,
) -> str:
    resolution = (
        f"* The screen's resolution is {processed_width}x{processed_height}."
        if coordinate_type == "absolute"
        else "* The screen's resolution is 1000x1000."
    )
    access_line = (
        "* CLI mode is enabled: you may use normal GUI actions and `execute_cli` shell commands. Choose whichever is more reliable for the current step."
        if use_cli
        else "* This is an interface to a desktop GUI. You do not have access to a terminal or applications menu. You must click on desktop icons to start applications."
    )
    lines = [
            "Use a mouse and keyboard to interact with a computer, and take screenshots.",
            access_line,
            "* Some applications may take time to start or process actions, so you may need to wait and take successive screenshots to see the results of your actions.",
            resolution,
    ]
    if use_cli:
        lines.extend(
            [
                "* Use GUI actions when visual interaction is appropriate; use `execute_cli` when a command-line operation is more direct or reliable.",
                "* Never output placeholder coordinates such as [0, 0].",
            ]
        )
    else:
        lines.extend(
            [
                "* Whenever you intend to move the cursor to click on an element like an icon, you should consult a screenshot to determine the coordinates of the element before moving the cursor.",
                "* If you tried clicking on a program or link but it failed to load, even after waiting, try adjusting your cursor position so that the tip of the cursor visually falls on the element that you want to click.",
                "* Make sure to click any buttons, links, icons, etc with the cursor tip in the center of the element. Don't click boxes on their edges unless asked.",
            ]
        )
    return "\n".join(lines)


def build_base_tools_def(
    processed_width: int,
    processed_height: int,
    coordinate_type: str,
    *,
    use_cli: bool = False,
    cli_tools: Optional[List[dict]] = None,
    cli_gui_sync_hint: str = "",
) -> Dict:
    properties = {
        "action": {
            "type": "string",
            "description": render_base_action_description(use_cli=use_cli),
            "enum": action_enum(base=True, use_cli=use_cli),
        },
        "keys": {
            "type": "array",
            "description": "Required only by `action=key`, `action=key_down`, or `action=key_up`.",
        },
        "text": {
            "type": "string",
            "description": "Required by `action=type` and `action=answer`. Optional for click actions (left_click, right_click, double_click, triple_click) to specify modifier keys (e.g., 'ctrl', 'shift', 'ctrl+shift'). Optional for scroll actions (scroll, hscroll) to specify a modifier key (e.g., 'shift', 'ctrl') to hold during scrolling.",
        },
        "coordinate": {"type": "array", "description": "(x, y) coordinates."},
        "pixels": {"type": "number", "description": "Scroll amount."},
        "time": {"type": "number", "description": "Seconds to wait."},
        "status": {
            "type": "string",
            "description": "Task status for terminate.",
            "enum": ["success", "failure"],
        },
    }
    maybe_add_command_parameter(
        properties,
        use_cli=use_cli,
        cli_tools=cli_tools,
        cli_gui_sync_hint=cli_gui_sync_hint,
    )
    return {
        "type": "function",
        "function": {
            "name": "computer_use",
            "description": build_description_prompt(
                processed_width,
                processed_height,
                coordinate_type,
                use_cli=use_cli,
                cli_tools=cli_tools,
            ),
            "parameters": {
                "type": "object",
                "required": ["action"],
                "properties": properties,
            },
        },
    }


def build_internal_tools_def(
    processed_width: int,
    processed_height: int,
    coordinate_type: str,
    *,
    use_cli: bool = False,
    cli_tools: Optional[List[dict]] = None,
    cli_gui_sync_hint: str = "",
) -> Dict:
    properties = {
        "action": {
            "type": "string",
            "description": INTERNAL_ACTION_DESCRIPTION_PROMPT,
            "enum": action_enum(base=False, use_cli=use_cli),
        },
        "keys": {
            "type": "array",
            "description": "Required only by `action=key`, `action=key_down`, or `action=key_up`.",
        },
        "text": {
            "type": "string",
            "description": "Required only by `action=type` and `action=call_user`.",
        },
        "coordinate": {
            "type": "array",
            "description": "(x, y) coordinates. Required only by `action=mouse_move` and `action=left_click_drag`, optional for `action=left_mouse_down` and `action=left_mouse_up`.",
        },
        "pixels": {
            "type": "number",
            "description": "Scroll amount. Required only by `action=scroll` or `action=hscroll`.",
        },
        "time": {
            "type": "number",
            "description": "Seconds to wait. Required only by `action=wait`.",
        },
        "status": {
            "type": "string",
            "description": "Task status for terminate.",
            "enum": ["success", "failure"],
        },
    }
    maybe_add_command_parameter(
        properties,
        use_cli=use_cli,
        cli_tools=cli_tools,
        cli_gui_sync_hint=cli_gui_sync_hint,
    )
    return {
        "type": "function",
        "function": {
            "name": "computer_use",
            "description": build_description_prompt(
                processed_width,
                processed_height,
                coordinate_type,
                use_cli=use_cli,
                cli_tools=cli_tools,
            ),
            "parameters": {
                "type": "object",
                "required": ["action"],
                "properties": properties,
            },
        },
    }


def build_execute_cli_tools_def() -> Dict:
    return {
        "type": "function",
        "function": {
            "name": "execute_cli",
            "description": render_cli_command_description(None),
            "parameters": {
                "type": "object",
                "required": ["command"],
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The full CLI command to run inside the VM.",
                    },
                },
            },
        },
    }


def build_base_system_prompt(
    tools_def: Dict,
    collapse_text: str,
    cli_tools: Optional[List[dict]] = None,
    cli_gui_sync_hint: str = "",
    cli_path_hint_mode: str = "none",
) -> str:
    if isinstance(tools_def, list):
        tools_json = "\n".join(json.dumps(tool, ensure_ascii=False) for tool in tools_def)
    else:
        tools_json = json.dumps(tools_def, ensure_ascii=False)
    path_hint = ""
    if cli_path_hint_mode == "discover":
        path_hint = f"\n# CLI path handling\n\n{CLI_PATH_DISCOVERY_PROMPT}\n"
    elif cli_path_hint_mode == "vscode_paths":
        path_hint = f"\n# CLI path handling\n\n{CLI_PATH_DISCOVERY_PROMPT}\n{VSCODE_PATH_PRIOR_PROMPT}\n"
    cli_mode_rules = ""
    if cli_tools is not None:
        cli_mode_rules = (
            "\n# CLI mode rules\n\n"
            "- This evaluation is in CLI mode, meaning the separate `execute_cli` function is available in addition to normal GUI actions.\n"
            "- For file-based inspection, edits, saves, exports, or verification covered by the listed CLI tools, call the separate `<function=execute_cli>` tool before GUI interaction.\n"
            "- Use GUI actions for visual editing/selection when they are more natural or when no listed CLI tool covers the operation.\n"
            "- Do not use application menus, file pickers, or a different application for an operation that a listed CLI command can perform directly.\n"
            "- Do not run registry tool names as shell commands. Use the concrete command form shown in the command parameter description.\n"
            "- After a successful CLI edit/save/export/verification, use that CLI feedback to decide whether to terminate instead of repeating GUI confirmation loops.\n"
            "- Use `wait` when the environment needs time after either GUI or CLI actions.\n"
            "- Use `terminate` only after the requested result is complete.\n"
            "- Never output placeholder coordinates such as [0, 0].\n"
        )
    return (
        "You are a multi-purpose intelligent assistant. Based on my requests, you can use tools to help me complete various tasks.\n\n"
        "# Tools\n\n"
        "You have access to the following functions:\n\n"
        "<tools>\n"
        + tools_json
        + "\n</tools>\n\n"
        "If you choose to call a function ONLY reply in the following format with NO suffix:\n\n"
        "<tool_call>\n"
        "<function=example_function_name>\n"
        "<parameter=example_parameter_1>\n"
        "value_1\n"
        "</parameter>\n"
        "<parameter=example_parameter_2>\n"
        "This is the value for the second parameter\n"
        "that can span\n"
        "multiple lines\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>\n\n"
        "<IMPORTANT>\n"
        "Reminder:\n"
        "- Function calls MUST follow the specified format: an inner <function=...></function> block must be nested within <tool_call></tool_call> XML tags\n"
        "- Required parameters MUST be specified\n"
        "- You may provide optional reasoning for your function call in natural language BEFORE the function call, but NOT after\n"
        "- If there is no function call available, answer the question like normal with your current knowledge and do not tell the user about function calls\n"
        f"- The current date is {datetime.today().strftime('%A, %B %d, %Y')}.\n"
        f"- Collapsed screenshots appear as text: {collapse_text}\n"
        "</IMPORTANT>\n\n"
        "# Response format\n\n"
        "Response format for every step:\n"
        "1) Action: a short imperative describing what to do.\n"
        "2) One or more <tool_call>...</tool_call> blocks, each containing one tool call.\n\n"
        "Rules:\n"
        "- Output exactly in the order: Action, then the <tool_call> block(s).\n"
        "- If multiple <tool_call> blocks are needed, they will be executed sequentially in the order you output them.\n"
        "- Prefer one <tool_call> for normal steps; use multiple only for tightly coupled low-level actions such as click-then-type or key sequences.\n"
        "- Use `<function=execute_cli>` for CLI commands. Use `<function=computer_use>` only for GUI actions.\n"
        "- Do not mix execute_cli with other tool calls in the same step unless the command is immediately required by the same atomic action.\n"
        "- Be brief: one sentence for Action.\n"
        "- Do not output anything else outside those parts.\n"
        "- If finishing, use action=terminate in the tool call."
        + cli_mode_rules
        + path_hint
    )


def build_internal_system_prompt(
    tools_def: Dict,
    collapse_text: str,
    cli_tools: Optional[List[dict]] = None,
    cli_gui_sync_hint: str = "",
) -> str:
    tools_json = json.dumps(tools_def, ensure_ascii=False)
    return (
        "You are a multi-purpose intelligent assistant. Based on my requests, you can use tools to help me complete various tasks.\n\n"
        "# Tools\n\n"
        "You have access to the following functions:\n\n"
        "<tools>\n"
        + tools_json
        + "\n</tools>\n\n"
        "If you choose to call a function ONLY reply in the following format with NO suffix:\n\n"
        "<tool_call>\n"
        "<function=example_function_name>\n"
        "<parameter=example_parameter_1>\n"
        "value_1\n"
        "</parameter>\n"
        "<parameter=example_parameter_2>\n"
        "This is the value for the second parameter\n"
        "that can span\n"
        "multiple lines\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>\n\n"
        "<IMPORTANT>\n"
        "Reminder:\n"
        "- Function calls MUST follow the specified format: an inner <function=...></function> block must be nested within <tool_call></tool_call> XML tags\n"
        "- Required parameters MUST be specified\n"
        "- You may provide optional reasoning for your function call in natural language BEFORE the function call, but NOT after\n"
        "- If there is no function call available, answer the question like normal with your current knowledge and do not tell the user about function calls\n"
        f"- The current date is {datetime.today().strftime('%A, %B %d, %Y')}.\n"
        f"- Collapsed screenshots appear as text: {collapse_text}\n"
        "</IMPORTANT>\n\n"
        "# Response format\n\n"
        "For normal UI interaction steps:\n"
        "1) Action: a short imperative describing what to do in the UI.\n"
        "2) A single <tool_call>...</tool_call> block.\n\n"
        "For terminal steps, you may either:\n"
        "- output a final natural-language response with no tool call, or\n"
        "- use an execute_cli, call_user, or terminate tool call.\n\n"
        "Rules:\n"
        "- For non-terminal UI steps, output exactly in the order: Action, <tool_call>.\n"
        "- Be brief: one sentence for Action.\n"
        "- Do not output anything after a tool call.\n"
        "- Use call_user when you need user information or confirmation.\n"
        "- Use terminate when you want to explicitly end the task with a success or failure status.\n"
        "- If the task is infeasible, say so explicitly in the response."
    )


def build_instruction_prompt(
    instruction: str,
    previous_actions_str: str,
    cli_results_str: str = "",
    cli_only: bool = False,
    cli_strict: bool = False,
) -> str:
    cli_section = f"\nPrevious CLI results:\n{cli_results_str}\n" if cli_results_str else ""
    cli_only_prefix = ""
    if cli_only:
        cli_only_prefix = (
            "CLI mode is enabled: you may use normal GUI actions and `action=execute_cli` shell commands. "
            "Prefer `execute_cli` for file inspection, edits, saves, exports, or verification covered by the listed CLI tools. "
            "For file-based tasks, make an `execute_cli` call before starting menu navigation or drag-based editing whenever a listed CLI tool can inspect or edit the current file. "
            "If a CLI command successfully creates or opens the target project file, continue using listed CLI commands with that same project path for later edits, saves, exports, and checks whenever covered. "
            "Choose GUI only when it is more appropriate or no listed CLI tool covers the operation; do not output placeholder coordinates such as [0, 0].\n\n"
        )
        if cli_strict:
            cli_only_prefix += (
                "CLI-strict debug mode is enabled: when a listed CLI command can perform a file edit, save, export, or verification, "
                "use the separate `<function=execute_cli>` tool for that operation instead of GUI menus, dialogs, drag creation, or manual typing. "
                "Use GUI actions only for visual inspection or operations not covered by the listed CLI registry.\n\n"
            )
    return (
        "\nPlease generate the next move according to the UI screenshot, instruction and previous actions.\n\n"
        f"{cli_only_prefix}"
        f"Instruction: {instruction}\n\n"
        f"Previous actions:\n"
        f"{previous_actions_str}"
        f"{cli_section}"
    )
