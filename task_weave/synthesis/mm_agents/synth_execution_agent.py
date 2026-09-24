"""synth_execution_agent.py — GUI+CLI execution agent for synthesis trajectory collection.

Prompt design mirrors kimi_agent.py (Thought / Action / Code format,
history compression) with CLI support via ```cli blocks.

Optionally accepts ``task_guidance`` as neutral environment/file context, such
as the currently opened project path and available CLI entry points. It is
appended to the instruction without framing it as a solution recipe.

Interface is compatible with the OSWorld run loop:
    response, actions, info_dict = agent.predict(instruction, obs)
    agent.reset(logger)

``actions`` is always a list of one element:
  - a pyautogui Python snippet  (str)
  - "WAIT"
  - "DONE"
  - "FAIL"
"""

from __future__ import annotations

import base64
import logging
import re
import time
import traceback
from typing import Dict, List, Optional, Tuple

import httpx
from loguru import logger

# ---------------------------------------------------------------------------
# Prompt templates
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT_BASE = """\
You are a computer use agent. You can operate the computer through both GUI \
(mouse/keyboard) and CLI (command-line) tools. You are given a task instruction, \
a screenshot of the current screen, and your previous interactions. Complete \
the task by issuing one action per step. Choose the most efficient tool for \
each step — use CLI for precise operations and GUI for visual tasks. \
The password of the computer is {password}.

**Tool 1 — GUI (mouse/keyboard):** Use pyautogui code in a ```python block.

For each step, respond in EXACTLY this format:
{format_block}

In the code section, use ONE of:
- A ```python block with pyautogui code (GUI action)
- A ```cli block with a shell command (CLI action, only when CLI tools are listed below)
- One of the following special functions in a ```code block:
  - {{"name": "computer.wait",      "parameters": {{"time": 3}}}}
  - {{"name": "computer.terminate", "parameters": {{"status": "success"}}}}
  - {{"name": "computer.terminate", "parameters": {{"status": "failure"}}}}

Use ``computer.terminate(status="success")`` when the task is complete.
Use ``computer.terminate(status="failure")`` only if the task is impossible.\
"""

_CLI_SECTION = """


**Tool 2 — CLI:** Execute a CLI tool using a ```cli block.
  Use the exact executable command format shown in the tool usage below.
  - For Blender tools, alias commands may be expanded by the system.
  - For draw.io tools, use `/home/user/.local/bin/cli-anything-drawio --json --project "<absolute .drawio path>" ...`.
  - Do not invent file paths. Use the current working file path supplied in the environment/file context.
  - CLI modifies the file on disk. The GUI may not auto-update — see app-specific sync instructions below.
  - **Always check CLI output** (rc and stdout). If rc ≠ 0, diagnose and retry.
  - Do not terminate with success immediately after a CLI command with rc ≠ 0; fix the command or verify the artifact with a successful command first.
  - Do not assume optional shell tools such as `jq` are installed. Use `python3` for JSON parsing when needed.
  - You can chain multiple CLI steps before switching to GUI.

## Example: CLI execution

To run a CLI tool, use a ```cli block:
```cli
modifier_set --object Cube --modifier Bevel --param width --value 0.05
```

## Available CLI Tools

{tool_lines}"""

_FORMAT_THINKING = """{thought}
## Action:
{action}
## Code:
{code}"""

_FORMAT_NON_THINKING = """## Thought
{thought}
## Action:
{action}
## Code:
{code}"""

_HISTORY_THINKING     = "◁think▷{thought}◁/think▷## Action:\n{action}\n"
_HISTORY_NON_THINKING = "## Thought:\n{thought}\n\n## Action:\n{action}\n"

_INSTRUCTION_TEMPLATE = (
    "# Task Instruction:\n{instruction}\n\n"
    "Please generate the next action based on the screenshot and previous steps.\n"
)

_STEP_TEMPLATE = "# Step {step_num}:\n"


# ---------------------------------------------------------------------------
# Inline thought extraction
# ---------------------------------------------------------------------------

def _extract_inline_thought(content: str) -> tuple[str, str]:
    """Extract thought from model content that embeds thinking inline.

    Handles these variants:
      1. "thought text...</think>## Action:..."
      2. "◁think▷thought text◁/think▷## Action:..."
      3. "# Step N:\\n◁think▷thought text◁/think▷## Action:..."
      4. Plain text before "## Action:" (no markers)

    Returns (thought_text, remaining_content_for_action_parsing).
    """
    # Strip leading "# Step N:" prefix (model echoing history format)
    stripped = re.sub(r"^#\s*Step\s+\d+\s*:?\s*\n?", "", content, count=1)

    # Try ◁/think▷ delimiter first (Unicode triangle style — from history template)
    m = re.match(r"^(?:◁think▷)?(.*?)◁/think▷(.*)", stripped, re.DOTALL)
    if m:
        thought = m.group(1).strip()
        remaining = m.group(2).lstrip()
        if not thought:
            return "", remaining
        return thought, remaining

    # Try </think> delimiter (HTML-style from model's native thinking)
    m = re.match(r"^(?:<think>)?(.*?)</think>(.*)", stripped, re.DOTALL)
    if m:
        return m.group(1).strip(), m.group(2).lstrip()

    # No explicit delimiter — extract text before ## Action:
    m = re.match(r"^(.*?)(##\s*Action\b.*)", stripped, re.DOTALL)
    if m and m.group(1).strip():
        return m.group(1).strip(), m.group(2)

    return "", stripped


# ---------------------------------------------------------------------------
# Response parser
# ---------------------------------------------------------------------------

def _parse_response(
    response: dict,
    screen_size: Tuple[int, int],
    thinking: bool,
) -> Tuple[str, List[str], dict]:
    """Return (action_text, [code], sections_dict)."""
    sections: dict = {}
    input_string = response.get("content", "").lstrip()

    try:
        if thinking:
            # reasoning_content is the primary source (some APIs use it)
            thought_text = response.get("reasoning_content", "").strip()
            # Fallback: extract from content if model embeds thinking inline
            if not thought_text:
                thought_text, input_string = _extract_inline_thought(input_string)
            sections["thought"] = thought_text
            m = re.search(r"^##\s*Action\b", input_string, flags=re.MULTILINE)
            if m:
                input_string = input_string[m.start():]
        else:
            tm = re.search(
                r"^##\s*Thought\s*:?[\n\r]+(.*?)(?=^##\s*Action:|^##|\Z)",
                input_string, re.DOTALL | re.MULTILINE,
            )
            sections["thought"] = tm.group(1).strip() if tm else ""

        am = re.search(
            r"^\s*##\s*Action\s*:?\s*[\n\r]+(.*?)(?=^\s*##|\Z)",
            input_string, re.DOTALL | re.MULTILINE,
        )
        sections["action"] = am.group(1).strip() if am else ""

        # CLI block takes priority (```cli ... ```)
        cli_blocks = re.findall(r"```cli\s*(.*?)\s*```", input_string, re.DOTALL | re.IGNORECASE)
        if cli_blocks:
            cli_cmd = cli_blocks[-1].strip()
            sections["original_code"] = cli_cmd
            sections["code"] = f"__CLI__:{cli_cmd}"
            logger.info(f"CLI action detected: {cli_cmd}")
            return sections["action"], [f"__CLI__:{cli_cmd}"], sections

        # python / code block
        code_blocks = re.findall(
            r"```(?:python|code)?\s*(.*?)\s*```", input_string, re.DOTALL | re.IGNORECASE
        )
        if not code_blocks:
            return "<Error>: no code block found", ["FAIL"], sections

        code_block = code_blocks[-1].strip()
        sections["original_code"] = code_block

        if "computer.wait" in code_block.lower():
            sections["code"] = "WAIT"
            return sections["action"], ["WAIT"], sections

        if "computer.terminate" in code_block.lower():
            lower = code_block.lower()
            if "success" in lower:
                sections["code"] = "DONE"
                return code_block, ["DONE"], sections
            else:
                sections["code"] = "FAIL"
                return code_block, ["FAIL"], sections

        # Scale relative coordinates → absolute pixels
        w, h = screen_size
        scaled = _scale_coords(code_block, w, h)
        sections["code"] = scaled
        return sections["action"], [scaled], sections

    except Exception as e:
        msg = f"<Error>: {e}\n{traceback.format_exc()}"
        logger.exception(msg)
        return msg, ["FAIL"], sections


# ---------------------------------------------------------------------------
# Coordinate scaling (same logic as kimi_agent.py)
# ---------------------------------------------------------------------------

import ast as _ast

_PARAM_MAP = {
    "click":       ["x", "y", "clicks", "interval", "button", "duration", "pause"],
    "rightClick":  ["x", "y", "duration", "tween", "pause"],
    "middleClick": ["x", "y", "duration", "tween", "pause"],
    "doubleClick": ["x", "y", "interval", "button", "duration", "pause"],
    "tripleClick": ["x", "y", "interval", "button", "duration", "pause"],
    "moveTo":      ["x", "y", "duration", "tween", "pause"],
    "dragTo":      ["x", "y", "duration", "button", "mouseDownUp", "pause"],
}


def _scale_coords(code: str, screen_w: int, screen_h: int) -> str:
    new_code = code
    for full_call in re.findall(r"(pyautogui\.\w+\([^\)]*\))", code):
        m = re.match(r"(pyautogui\.(\w+))\((.*)\)", full_call, re.DOTALL)
        if not m:
            continue
        func_expr, func_base, args_str = m.group(1), m.group(2), m.group(3)
        param_names = _PARAM_MAP.get(func_base, [])
        try:
            parsed = _ast.parse(f"f({args_str})").body[0].value
        except SyntaxError:
            continue
        args: dict = {}
        for idx, arg in enumerate(parsed.args):
            if idx < len(param_names):
                try:
                    args[param_names[idx]] = _ast.literal_eval(arg)
                except Exception:
                    pass
        for kw in parsed.keywords:
            try:
                args[kw.arg] = _ast.literal_eval(kw.value)
            except Exception:
                pass
        if "x" not in args or "y" not in args:
            continue
        x, y = float(args["x"]), float(args["y"])
        if x <= 1.0 and y <= 1.0:
            args["x"] = int(round(x * screen_w))
            args["y"] = int(round(y * screen_h))
        reconstructed: list[str] = []
        for p in param_names:
            if p not in args:
                break
            v = args[p]
            reconstructed.append(f"'{v}'" if isinstance(v, str) else str(v))
        used = set(param_names[:len(reconstructed)])
        for kw in parsed.keywords:
            if kw.arg not in used:
                v = args.get(kw.arg)
                if v is None:
                    continue
                reconstructed.append(f"{kw.arg}='{v}'" if isinstance(v, str) else f"{kw.arg}={v}")
        new_code = new_code.replace(full_call, f"{func_expr}({', '.join(reconstructed)})")
    return new_code


# ---------------------------------------------------------------------------
# CLI result placement
# ---------------------------------------------------------------------------

def _cli_text_item(prev_action: str, step_num: int) -> Optional[dict]:
    """If ``prev_action`` carries a CLI execution sentinel (``→ [rc=...]``
    appended by the runner after executing a ``__CLI__:`` action), return a
    ``{"type": "text"}`` content item to prepend to the next user message;
    otherwise return ``None``.

    Why: each CLI's stdout/rc must travel with the screenshot that reflects
    its effect, not be lumped into a trailing block on the last user.
    """
    if not isinstance(prev_action, str) or "→ [rc=" not in prev_action:
        return None
    return {
        "type": "text",
        "text": f"# Previous CLI Result:\nStep {step_num} CLI result: {prev_action}",
    }


# ---------------------------------------------------------------------------
# SynthExecutionAgent
# ---------------------------------------------------------------------------

class SynthExecutionAgent:
    """GUI-only execution agent for OSWorld synthesis trajectory collection.

    Parameters
    ----------
    model               : LLM model name (e.g. "kimi-k2.5")
    api_key             : API key
    base_url            : API base URL
    max_steps           : hard step limit (agent issues FAIL at limit)
    max_image_history   : how many recent steps keep their screenshot in context
    screen_size         : (width, height) of the VM screen
    thinking            : whether the model uses reasoning / thinking mode
    password            : VM sudo password shown in system prompt
    temperature         : sampling temperature
    max_tokens          : max tokens per LLM call
    tools               : optional list of CLI tool dicts {name, description, usage}
                          (reserved for future CLI use; injects Tool 2 section)
    cli_tools           : task-level CLI tool list (takes precedence over tools if both given)
    bpy_reference       : optional bpy API quick reference text appended to system prompt
    """

    @staticmethod
    def _build_system_prompt(password: str, thinking: bool, tools: list, bpy_reference: str = "", cli_gui_sync_hint: str = "") -> str:
        fmt = _FORMAT_THINKING if thinking else _FORMAT_NON_THINKING
        base = _SYSTEM_PROMPT_BASE.format(password=password, format_block=fmt)
        if tools:
            tool_lines = "\n".join(
                f"{t['name']}: {t['description']}  |  usage: {t['usage']}"
                for t in tools
            )
            base += _CLI_SECTION.format(tool_lines=tool_lines)
            if cli_gui_sync_hint:
                base += f"\n{cli_gui_sync_hint}\n"
        if bpy_reference:
            base += f"\n\n## bpy API Quick Reference\n\n{bpy_reference}"
        return base

    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str,
        max_steps: int = 15,
        max_image_history: int = 3,
        screen_size: Tuple[int, int] = (1920, 1080),
        thinking: bool = True,
        password: str = "osworld-public-evaluation",
        temperature: float = 1.0,
        max_tokens: int = 4096,
        tools: Optional[List[dict]] = None,
        cli_tools: Optional[List[dict]] = None,
        bpy_reference: str = "",
        cli_gui_sync_hint: str = "",
        **kwargs,
    ):
        self.model             = model
        self.api_key           = api_key
        self.base_url          = base_url.rstrip("/")
        self.max_steps         = max_steps
        self.max_image_history = max_image_history
        self.screen_size       = screen_size
        self.thinking          = thinking
        self.password          = password
        self.temperature       = temperature
        self.max_tokens        = max_tokens
        self.cli_tools         = cli_tools if cli_tools is not None else (tools or [])
        self.tools             = self.cli_tools  # backward-compat alias

        self.system_prompt   = self._build_system_prompt(password, thinking, self.cli_tools, bpy_reference, cli_gui_sync_hint)
        self.history_tmpl    = _HISTORY_THINKING if thinking else _HISTORY_NON_THINKING

        # per-episode state
        self.observations: list = []
        self.actions:          list = []
        self.cots:             list = []
        self.last_messages:    list = []   # sanitised (base64 stripped) — for logging
        self.last_messages_raw: list = []  # with actual base64 — for SFT export
        self.llm_usages: list[Optional[dict]] = []

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def reset(self, _logger=None, **kwargs):
        if _logger is not None:
            global logger
            logger = _logger
        self.observations = []
        self.actions      = []
        self.cots         = []
        self.last_messages     = []
        self.last_messages_raw = []
        self.llm_usages = []

    def episode_token_usage(self) -> dict:
        """Return OpenAI-compatible usage totals for the current episode."""
        reported = [usage for usage in self.llm_usages if usage is not None]
        prompt_tokens = sum(int(usage.get("prompt_tokens", 0) or 0) for usage in reported)
        completion_tokens = sum(int(usage.get("completion_tokens", 0) or 0) for usage in reported)
        total_tokens = sum(
            int(usage.get("total_tokens", usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)) or 0)
            for usage in reported
        )
        return {
            "request_count": len(self.llm_usages),
            "reported_usage_calls": len(reported),
            "missing_usage_calls": len(self.llm_usages) - len(reported),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "complete": len(reported) == len(self.llm_usages),
            "per_request": self.llm_usages,
        }

    # ── predict ───────────────────────────────────────────────────────────────

    def predict(
        self,
        instruction: str,
        obs: Dict,
        task_guidance: Optional[str] = None,
        step_idx: Optional[int] = None,
    ) -> Tuple[dict, List[str], dict]:
        """Return (raw_response_dict, [action_code], info_dict).

        ``task_guidance`` — optional environment/file context to append to the
                            instruction, such as current project paths and CLI
                            entry points.
        """
        if step_idx is not None:
            logger.info(f"========= {self.model} Step {step_idx} =========")

        # Build instruction text
        full_instruction = instruction
        if task_guidance:
            full_instruction += f"\n\n# Environment and file context:\n{task_guidance}"

        instruction_prompt = _INSTRUCTION_TEMPLATE.format(instruction=full_instruction)

        # Build messages
        messages: list[dict] = [{"role": "system", "content": self.system_prompt}]

        history_texts: list[str] = []
        cutoff = len(self.actions) - self.max_image_history

        for i in range(len(self.actions)):
            history_content = _STEP_TEMPLATE.format(step_num=i + 1) + self.history_tmpl.format(
                thought=self.cots[i].get("thought", ""),
                action=self.cots[i].get("action", ""),
            )
            if i > cutoff - 1:
                # In-window: emit the screenshot AT start of step (i+1). If the
                # previous step (i, 1-indexed) was a CLI, prepend its result so
                # the CLI output sits with the screenshot that reflects it.
                user_content: list[dict] = []
                if i >= 1:
                    cli_item = _cli_text_item(self.actions[i - 1], i)
                    if cli_item is not None:
                        user_content.append(cli_item)
                user_content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{base64.b64encode(self.observations[i]['screenshot']).decode()}"},
                })
                messages.append({"role": "user", "content": user_content})
                messages.append({"role": "assistant", "content": history_content})
            else:
                history_texts.append(history_content)
                if i == cutoff - 1 and history_texts:
                    messages.append({"role": "assistant", "content": "\n".join(history_texts)})

        # Current observation: prepend the previous step's CLI result (if any),
        # then the screenshot, then the task instruction text.
        current_content: list[dict] = []
        if self.actions:
            cli_item = _cli_text_item(self.actions[-1], len(self.actions))
            if cli_item is not None:
                current_content.append(cli_item)
        current_content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/png;base64,{base64.b64encode(obs['screenshot']).decode()}"},
        })
        current_content.append({"type": "text", "text": instruction_prompt})
        messages.append({"role": "user", "content": current_content})

        # Sanitize for logging; keep raw for SFT export
        self.last_messages     = _sanitize_messages(messages)
        self.last_messages_raw = messages

        # Call LLM with retries
        response = None
        for attempt in range(5):
            try:
                response = self._call_llm(messages)
                if response:
                    break
            except Exception as e:
                logger.warning(f"LLM call attempt {attempt + 1} failed: {e}")
                time.sleep(3)

        if not response:
            return {}, ["FAIL"], {"thought": "", "action": "LLM call failed"}

        action_text, codes, info_dict = _parse_response(response, self.screen_size, self.thinking)

        # Retry if model forgot to include code block (up to 4 retries)
        if codes == ["FAIL"] and "no code block found" in action_text:
            for _retry in range(4):
                logger.warning(f"No code block in response, retrying ({_retry + 1}/4)...")
                time.sleep(2)
                # On later retries, append a format reminder to the last user message
                if _retry >= 2 and messages:
                    reminder = (
                        "\n\nIMPORTANT: Your response MUST contain a code block. "
                        "Use ```python ... ``` for GUI actions, ```cli ... ``` for CLI commands, "
                        "or ```code ... ``` for special actions like computer.terminate."
                    )
                    last_msg = messages[-1]
                    if isinstance(last_msg.get("content"), list):
                        for part in last_msg["content"]:
                            if isinstance(part, dict) and part.get("type") == "text":
                                if reminder not in part["text"]:
                                    part["text"] += reminder
                                break
                response = None
                for attempt in range(3):
                    try:
                        response = self._call_llm(messages)
                        if response:
                            break
                    except Exception as e:
                        logger.warning(f"Retry LLM call attempt {attempt + 1} failed: {e}")
                        time.sleep(3)
                if not response:
                    continue
                action_text, codes, info_dict = _parse_response(response, self.screen_size, self.thinking)
                if codes != ["FAIL"] or "no code block found" not in action_text:
                    break

        # Enforce step limit
        current_step = len(self.actions) + 1
        if current_step >= self.max_steps and codes[0] not in ("DONE", "FAIL", "WAIT"):
            logger.warning(f"Max steps {self.max_steps} reached. Forcing FAIL.")
            codes = ["FAIL"]
            info_dict["code"] = "FAIL"

        # Update episode state
        self.observations.append(obs)
        self.actions.append(action_text)
        self.cots.append(info_dict)

        logger.info(f"Action: {action_text}")
        logger.info(f"Code:   {codes}")

        return response, codes, info_dict

    # ── LLM call ──────────────────────────────────────────────────────────────

    def _call_llm(self, messages: list) -> dict | None:
        # The sjtu GPT-5.5 gateway rejects non-default temperatures.
        temperature = 1 if self.model == "sjtu/gpt-5.5" else self.temperature
        payload = {
            "model":       self.model,
            "messages":    messages,
            "max_tokens":  self.max_tokens,
            "temperature": temperature,
        }
        for _ in range(20):
            try:
                with httpx.Client(timeout=1200, verify=False, trust_env=False) as client:
                    resp = client.post(
                        f"{self.base_url}/chat/completions",
                        headers={
                            "Content-Type":  "application/json",
                            "Authorization": f"Bearer {self.api_key}",
                        },
                        json=payload,
                    )
            except Exception as e:
                logger.error(f"HTTP error: {e}")
                time.sleep(5)
                continue

            if resp.status_code != 200:
                logger.error(f"LLM HTTP {resp.status_code}: {resp.text[:300]}")
                time.sleep(5)
                continue

            data = resp.json()
            usage = data.get("usage")
            self.llm_usages.append(dict(usage) if isinstance(usage, dict) else None)
            if data["choices"][0].get("finish_reason") == "stop":
                return data["choices"][0]["message"]

            logger.error("LLM did not finish with stop, retrying...")
            time.sleep(5)

        return None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sanitize_messages(messages: list) -> list:
    result = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            new_content = []
            for item in content:
                if item.get("type") == "image_url":
                    new_content.append({"type": "image_url", "image_url": {"url": "[base64_omitted]"}})
                else:
                    new_content.append(item)
            result.append({"role": msg["role"], "content": new_content})
        else:
            result.append({"role": msg["role"], "content": content or ""})
    return result
