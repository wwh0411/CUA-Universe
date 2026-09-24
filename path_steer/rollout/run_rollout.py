"""Docker-parallel SFT rollout for file-based synthesised tasks.

Usage
-----
    python synthesis/runners/run_rollout.py \
        --config synthesis/config_rollout.yaml

    # or CLI args:
    python synthesis/runners/run_rollout.py \
        --task-dir synthesis_output/file_based_split_v2/objaverse_test_011 \
        --qcow2-path /path/to/Ubuntu.qcow2 \
        --model kimi-k2-5 \
        --base-url https://dashscope.aliyuncs.com/compatible-mode/v1 \
        --n-parallel 2 \
        --n-attempts 3 \
        --max-steps 15 \
        --output-dir rollout_output/objaverse_test_011

Each task is attempted n_attempts times, each on a fresh Docker container.
At most n_parallel containers run simultaneously (ThreadPoolExecutor).
"""

from __future__ import annotations

import argparse
import base64
import datetime
import json
import os
import re
import shlex
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_ROOT))

import requests
from loguru import logger
from rich.console import Console
from rich.panel import Panel

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.capture import _allocate_ports, _get_used_ports, _remove_container, _start_container, _wait_vm_ready
from task_weave.synthesis.mm_agents.synth_execution_agent import SynthExecutionAgent
try:
    from mm_agents.gpt54_agent import GPT54Agent
except Exception:
    GPT54Agent = None
try:
    from mm_agents.qwen import QwenAgent
except Exception:
    QwenAgent = None
try:
    from mm_agents.seed_agent import SeedAgent
except Exception:
    SeedAgent = None
from task_weave.synthesis.adapters import get_adapter
from task_weave.synthesis.explore.introspection import prepare_seed_on_vm
from task_weave.synthesis.cli_tools import (
    DRAWIO_CLI_BIN,
    parse_cli_command,
    expand_tool,
    load_cli_registry,
    normalize_cli_command,
)
from task_weave.synthesis.seed_manifest import SeedRecord, load_seed_manifest
from task_weave.synthesis.evaluation.vlm_judge import vlm_judge_trajectory, build_evidence
from task_weave.synthesis.task_payload import task_instruction

DEFAULT_JUDGE_MODEL = "azure.gpt-5.2-2025-12-11"
LEGACY_LIBREOFFICE_CLI_TOKENS = (
    ".lo-cli.json",
)

# Sentences containing these tokens contradict the LibreOffice "edit the open document, no reload" model.
# They are stripped from task_guidance before injection. The sync hint policy is set by the adapter, and
# the synthesis prompt forbids them, but the LLM occasionally regenerates revert/reload steps anyway.
LIBREOFFICE_GUIDANCE_FORBIDDEN_TOKENS = (
    "file > revert",
    "file>revert",
    "revert",
    "reload",
    "reopen",
    "close and reopen",
    "document json",
)

LIBREOFFICE_RAW_ALIAS_PREFIXES = (
    ("writer list", "libreoffice_writer_list"),
    ("document save", "libreoffice_document_save"),
    ("document info", "libreoffice_document_info"),
    ("writer add-paragraph", "libreoffice_writer_add_paragraph"),
    ("writer add-heading", "libreoffice_writer_add_heading"),
    ("writer add-list", "libreoffice_writer_add_list"),
    ("writer table-list", "libreoffice_writer_table_list"),
    ("writer table-insert-row", "libreoffice_writer_table_insert_row"),
    ("writer table-set-cell", "libreoffice_writer_table_set_cell"),
    ("writer table-set-row-background", "libreoffice_writer_table_set_row_background"),
    ("writer add-page-break", "libreoffice_writer_add_page_break"),
    ("style list", "libreoffice_style_list"),
    ("export presets", "libreoffice_export_presets"),
    ("export preset-info", "libreoffice_export_preset_info"),
    ("export render", "libreoffice_export_render"),
)

# Lock to prevent port allocation races between parallel workers
_container_lock = threading.Lock()
# Track all ports ever allocated in this process to avoid reuse races
_allocated_ports: set[int] = set()
# Counter to stagger container starts (avoid 6 QEMU boots hammering IO at once)
_boot_counter = 0


def _instruction_file_path(instruction: str, suffix: str, default_dir: str = "/home/user/Documents") -> str:
    """Extract a quoted target filename from the task text and map it into the VM."""
    if not instruction:
        return ""
    suffix_l = suffix.lower()
    quoted = re.findall(r"['\"]([^'\"]+)['\"]", instruction)
    unquoted = re.findall(r"([A-Za-z0-9][A-Za-z0-9 _().,\-]*" + re.escape(suffix) + r")\b", instruction, flags=re.IGNORECASE)
    for candidate in quoted + unquoted:
        name = candidate.strip()
        if name.lower().endswith(suffix_l):
            if name.startswith("/"):
                return name
            return f"{default_dir}/{os.path.basename(name)}"
    return ""


def _split_cli_alias_shell_suffix(command: str) -> tuple[str, str]:
    """Split an alias-style CLI command from a trailing shell filter/redirection."""
    command = re.sub(r"\s+->\s+.*$", "", command).strip()
    quote = ""
    escaped = False
    for idx, ch in enumerate(command):
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if quote:
            if ch == quote:
                quote = ""
            continue
        if ch in ("'", '"'):
            quote = ch
            continue
        if ch in "|;<>":
            return command[:idx].rstrip(), command[idx:].lstrip()
        if ch == "&" and idx + 1 < len(command) and command[idx + 1] == "&":
            return command[:idx].rstrip(), command[idx:].lstrip()
    return command.strip(), ""


def _looks_like_chained_cli(command: str) -> bool:
    return bool(re.search(r"\s(?:&&|\|\||;|\|)\s", command or ""))


def _compact_cli_output(output: str, limit: int = 4000) -> str:
    """Preserve both beginning and end of long CLI output for model feedback."""
    if len(output) <= limit:
        return output
    head = max(1000, limit // 2)
    tail = max(1000, limit - head)
    return output[:head] + f"\n... [truncated {len(output) - head - tail} chars] ...\n" + output[-tail:]


def _format_cli_result(info: dict) -> str:
    """Compact VM CLI feedback into the cross-agent next-turn protocol."""
    rc = info.get("cli_returncode", -1)
    output = _compact_cli_output(str(info.get("cli_output", "") or ""))
    error = _compact_cli_output(str(info.get("cli_error", "") or ""), limit=2000)
    return f"rc={rc}, output={output}, error={error}"


def _allocate_ports_safe(base_port: int, count: int) -> list[int]:
    """Allocate ports, excluding any previously used in this process."""
    used = _get_used_ports() | _allocated_ports
    allocated = []
    port = base_port
    while len(allocated) < count and port < 65535:
        if port not in used:
            allocated.append(port)
            used.add(port)
        port += 1
    if len(allocated) < count:
        raise RuntimeError(f"Could not allocate {count} ports from {base_port}")
    _allocated_ports.update(allocated)
    return allocated


def _start_container_safe(qcow2_path: str, container_name: str):
    """Allocate server/VNC ports and start the container without a port race."""
    global _boot_counter
    with _container_lock:
        stagger = (_boot_counter % 4) * 15  # stagger QEMU boots by 15s each, cap at 45s
        _boot_counter += 1
    if stagger > 0:
        logger.info(f"[rollout] stagger wait {stagger}s before starting container")
        time.sleep(stagger)

    last_err: Exception | None = None
    for _retry in range(8):
        try:
            with _container_lock:
                server_port_base = int(os.environ.get("OSWORLD_ROLLOUT_SERVER_PORT_BASE", "5000"))
                vnc_port_base = int(os.environ.get("OSWORLD_ROLLOUT_VNC_PORT_BASE", "8006"))
                ports = _allocate_ports_safe(server_port_base, 1)
                vnc_ports = _allocate_ports_safe(vnc_port_base, 1)
                container = _start_container(qcow2_path, container_name, ports[0], vnc_ports[0])
                return container, ports[0]
        except Exception as start_err:
            last_err = start_err
            err_text = str(start_err).lower()
            is_port_conflict = (
                "port is already allocated" in err_text
                or "bind: address already in use" in err_text
                or "address already in use" in err_text
            )
            is_transient_docker_error = (
                "read timed out" in err_text
                or "unixhttpconnectionpool" in err_text
                or "server disconnected" in err_text
            )
            if not (is_port_conflict or is_transient_docker_error):
                raise
            logger.warning(f"[rollout] transient container start error for {container_name}: {start_err}; retrying...")
            os.system(f"docker rm -f {container_name} >/dev/null 2>&1 || true")
            time.sleep(5)
    raise RuntimeError(f"Failed to start {container_name} after port retries: {last_err}")


# ---------------------------------------------------------------------------
# VMEnvAdapter — adapts VMHandle to DesktopEnv-like interface
# ---------------------------------------------------------------------------

class _ControllerShim:
    """Minimal shim for env.controller used by run_one_attempt."""

    def __init__(self, vm: VMHandle):
        self._vm = vm

    def get_screenshot(self) -> bytes:
        return self._vm.screenshot_bytes()

    def execute(self, code: str):
        self._vm.gui(code, wait=0)

    def start_recording(self):
        pass

    def end_recording(self, path: str):
        pass


class VMEnvAdapter:
    """Adapt VMHandle to the DesktopEnv interface expected by run_one_attempt."""

    def __init__(self, vm: VMHandle, blend_file: str = "", cli_tools: list[dict] | None = None,
                 auto_revert: bool = False):
        self._vm = vm
        self._blend_file = blend_file
        self._blend_file_original = blend_file  # keep original as fallback
        self._cli_tools = cli_tools or []
        self._auto_revert = auto_revert
        self.vm_ip = vm.vm_ip
        self.server_port = vm.server_port
        self.controller = _ControllerShim(vm)

    def reset(self, task_config: dict = None):
        pass  # setup done externally before calling run_one_attempt

    def _query_current_blend_file(self) -> str | None:
        """Query the running Blender GUI instance for its current filepath.

        Uses xdotool+xprop to read the window title (Blender shows the filename
        in the title bar), or falls back to a bpy script via blender's --python-expr
        on the last-saved file. Returns None if detection fails.
        """
        # Approach: run a Python snippet inside the running Blender via its
        # command port or by reading the most recently modified .blend file.
        # Most reliable: parse Blender's window title which shows the current file.
        try:
            result = self._vm.shell(
                "DISPLAY=:0 xdotool search --name '[Bb]lender' getactivewindow getwindowname 2>/dev/null"
                " || DISPLAY=:0 xdotool search --name '.blend' getwindowname 2>/dev/null",
                wait=3.0,
            )
            if result.get("returncode") == 0 and result.get("stdout", "").strip():
                title = result["stdout"].strip().splitlines()[-1]
                # Blender title format: "filename.blend - Blender" or "filename.blend* - Blender"
                # or full path like "/home/user/Documents/file.blend - Blender"
                import re as _re
                m = _re.match(r"^(.+?\.blend)\*?\s*[-—]", title)
                if m:
                    filepath = m.group(1).strip()
                    # If it's just a filename (no path), prepend common directory
                    if "/" not in filepath:
                        filepath = f"/home/user/Documents/{filepath}"
                    if filepath != self._blend_file:
                        logger.info(f"[rollout] Blender working file updated: {self._blend_file} -> {filepath}")
                        return filepath
        except Exception as e:
            logger.debug(f"[rollout] _query_current_blend_file failed: {e}")
        return None

    def _get_obs(self) -> dict:
        return {
            "screenshot": self._vm.screenshot_bytes(),
            "accessibility_tree": None,
            "terminal": None,
            "instruction": None,
        }

    def step(self, action: str, sleep_time: float = 1.0) -> tuple:
        if (
            isinstance(action, str) and action.startswith("__CLI__:")
        ) or (
            isinstance(action, dict) and action.get("action_type") == "execute_cli"
        ):
            raw_cmd = str(action.get("command", "")) if isinstance(action, dict) else action[len("__CLI__:"):]
            if isinstance(action, dict) and _looks_like_chained_cli(raw_cmd):
                time.sleep(sleep_time)
                obs = self._get_obs()
                return obs, 0.0, False, {
                    "cli_output": "",
                    "cli_returncode": 2,
                    "cli_error": (
                        "execute_cli accepts exactly one CLI command per call; "
                        "do not chain commands with &&, ||, ;, or pipes."
                    ),
                    "cli_parsed_tool": None,
                }
            # Before expanding, check if Blender's working file has changed (e.g. Save As)
            updated_path = self._query_current_blend_file()
            if updated_path:
                self._blend_file = updated_path
            # Try to parse as a registered CLI tool command
            alias_cmd, shell_suffix = _split_cli_alias_shell_suffix(raw_cmd)
            parsed = parse_cli_command(alias_cmd, tools=self._cli_tools)
            if parsed:
                cmd = expand_tool(parsed["tool"], parsed["params"], self._blend_file, tools=self._cli_tools)
                if cmd and shell_suffix:
                    cmd = f"{cmd} {shell_suffix}"
            else:
                cmd = None
            if not cmd:
                # Fallback: execute the raw command as-is. This preserves fixed
                # non-Blender CLI commands whose names/params must not be rewritten.
                cmd = raw_cmd
            cmd = normalize_cli_command(cmd, self._blend_file)
            result = self._vm.shell(cmd, wait=0)
            time.sleep(sleep_time)
            # Auto-revert: after successful CLI op, tell Blender GUI to reload
            if self._auto_revert and result.get("returncode", -1) == 0:
                self._trigger_blender_revert()
            obs = self._get_obs()
            return obs, 0.0, False, {
                "cli_output": result.get("stdout", ""),
                "cli_returncode": result.get("returncode", -1),
                "cli_error": result.get("stderr", ""),
                "cli_parsed_tool": parsed["tool"] if parsed else None,
            }
        else:
            self._vm.gui(action, wait=0)
            time.sleep(sleep_time)
            obs = self._get_obs()
            return obs, 0.0, False, {}

    def evaluate(self):
        return 0.0

    def close(self):
        pass

    def _trigger_blender_revert(self):
        """Send File > Revert via pyautogui to sync Blender GUI with CLI changes.

        Strategy: click viewport center for focus, F3 operator search,
        type 'revert' (lowercase — Blender search is case-insensitive),
        Enter to select, Enter to confirm dialog.
        """
        revert_code = (
            "import pyautogui, time\n"
            "pyautogui.FAILSAFE = False\n"
            "w, h = pyautogui.size()\n"
            "pyautogui.click(w // 2, h // 2)\n"
            "time.sleep(0.3)\n"
            "pyautogui.press('f3')\n"
            "time.sleep(0.8)\n"
            "pyautogui.typewrite('revert', interval=0.05)\n"
            "time.sleep(0.8)\n"
            "pyautogui.press('enter')\n"
            "time.sleep(0.8)\n"
            "pyautogui.press('enter')\n"
        )
        self._vm.gui(revert_code, wait=3.0)


def _merge_cli_tools(*tool_lists: list[dict] | None) -> list[dict]:
    """Merge CLI tool definitions by name, preserving the first definition."""
    merged: list[dict] = []
    seen: set[str] = set()
    for tools in tool_lists:
        for tool in tools or []:
            if not isinstance(tool, dict):
                continue
            name = tool.get("name")
            if not isinstance(name, str) or not name or name in seen:
                continue
            merged.append(tool)
            seen.add(name)
    return merged


def _resolve_rollout_cli_tools(app_name: str, adapter, task_pkg: dict) -> tuple[list[dict], list[dict]]:
    """Return execution and prompt CLI registries for a rollout task.

    App adapters may expose a narrower, safer registry than the app-wide JSON
    registry. LibreOffice Writer depends on this because the full registry
    includes raw inspection/editing tools that are useful for development but
    should not be available to the rollout agent.
    """
    adapter_tools: list[dict] | None = None
    if adapter is not None and hasattr(adapter, "get_cli_registry"):
        try:
            adapter_tools = adapter.get_cli_registry()
        except Exception as exc:
            logger.warning(f"[rollout] adapter CLI registry failed for {app_name}: {exc}")
            adapter_tools = None

    exec_cli_tools = adapter_tools if adapter_tools is not None else load_cli_registry(app_name)

    task_cli_tools = task_pkg.get("cli_tools", [])
    prompt_cli_tools = _merge_cli_tools(exec_cli_tools, task_cli_tools)

    # For adapter-scoped registries, do not let task packages reintroduce
    # tools hidden by the adapter (for example LibreOffice document json).
    if adapter_tools is not None:
        allowed = {tool.get("name") for tool in exec_cli_tools if isinstance(tool, dict)}
        prompt_cli_tools = [
            tool for tool in prompt_cli_tools
            if isinstance(tool, dict) and tool.get("name") in allowed
        ]

    return exec_cli_tools, prompt_cli_tools


def _is_gpt_model(model_name: str) -> bool:
    model_l = str(model_name or "").lower()
    return "gpt" in model_l


def _minimal_path_context(
    task_pkg: dict,
    *,
    working_file_vm_path: str = "",
    prompt_cli_tools: list[dict] | None = None,
) -> str:
    """Return no-hint task context: paths and available CLI entry points only."""
    lines: list[str] = []

    def add(label: str, value: object) -> None:
        if isinstance(value, str) and value.strip():
            line = f"{label}: `{value.strip()}`"
            if line not in lines:
                lines.append(line)

    seed_resource = task_pkg.get("seed_resource")
    if not isinstance(seed_resource, dict):
        seed_resource = {}
    metadata = task_pkg.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}

    add("Current/open file path", working_file_vm_path)
    add("Result path", task_pkg.get("result_vm_path"))
    add("Scored artifact path", _scored_result_path(task_pkg, str(task_pkg.get("result_vm_path", "") or working_file_vm_path)))
    add("Prepared CLI project path", task_pkg.get("prepared_cli_project_path") or metadata.get("prepared_cli_project_path") or seed_resource.get("prepared_cli_project_path"))
    add("Seed project path", seed_resource.get("project_vm_path") or seed_resource.get("launch_vm_path"))

    expected = task_pkg.get("expected")
    if isinstance(expected, dict):
        for key in ("export_vm_path", "output_vm_path", "image_vm_path", "file_exists"):
            value = expected.get(key)
            if isinstance(value, str):
                add(f"Expected {key}", value)
            elif isinstance(value, list):
                for item in value:
                    add(f"Expected {key}", item)

    return "\n".join(lines)


def _sanitize_libreoffice_guidance(guidance: str | None) -> str | None:
    if not guidance:
        return guidance
    original = str(guidance)

    def _raw_command_to_alias(match: re.Match) -> str:
        tail = re.sub(r"\s+", " ", match.group(1).strip())
        for prefix, alias in LIBREOFFICE_RAW_ALIAS_PREFIXES:
            if tail == prefix:
                return f"`{alias}`"
            if tail.startswith(prefix + " "):
                return f"`{alias} {tail[len(prefix):].strip()}`"
        return match.group(0)

    cleaned = re.sub(
        r"`[^`]*cli-anything-libreoffice[^`]*?--project\s+(?:\"[^\"]+\"|'[^']+'|\S+)\s+([^`]+)`",
        _raw_command_to_alias,
        original,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"`[^`]*\.lo-cli\.json[^`]*`",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    parts = re.split(r"(?<=[.!?。])\s+", cleaned)
    kept = [
        part for part in parts
        if part
        and not any(token in part.lower() for token in LEGACY_LIBREOFFICE_CLI_TOKENS)
        and not any(token in part.lower() for token in LIBREOFFICE_GUIDANCE_FORBIDDEN_TOKENS)
    ]
    cleaned = re.sub(r"\s{2,}", " ", " ".join(kept)).strip()
    removed = cleaned != original.strip()
    if removed:
        suffix = (
            "For LibreOffice CLI, use only listed registry aliases such as `libreoffice_writer_list`; the runner expands them to the current open document path."
        )
        cleaned = f"{cleaned} {suffix}".strip()
    return cleaned or None


def _ensure_drawio_cli(vm: VMHandle) -> None:
    """Install/check draw.io CLI harness inside the rollout VM."""
    # Check if CLI actually works by running --help
    check = vm.shell(f"{DRAWIO_CLI_BIN} --help 2>&1", wait=0.5)
    check_stdout = check.get("stdout") or ""
    if ("Usage:" in check_stdout
            and "ModuleNotFoundError" not in check_stdout
            and "ImportError" not in check_stdout):
        return  # CLI works

    # CLI broken or missing — (re)install
    logger.info("[rollout] draw.io CLI not working, reinstalling...")
    install_cmd = (
        "pip install --force-reinstall /home/user/CLI-Anything/drawio/agent-harness "
        "2>&1 | tail -20"
    )
    old_timeout = vm.timeout
    vm.timeout = max(vm.timeout, 120)
    try:
        result = vm.shell(install_cmd, wait=0.5)
    finally:
        vm.timeout = old_timeout

    # Verify installation
    verify = vm.shell(f"{DRAWIO_CLI_BIN} --help 2>&1", wait=0.5)
    verify_stdout = verify.get("stdout") or ""
    if "Usage:" not in verify_stdout or "ModuleNotFoundError" in verify_stdout:
        logger.warning(
            "[rollout] draw.io CLI harness install failed: "
            f"stdout={verify_stdout[-300:]}"
        )
    else:
        logger.info("[rollout] draw.io CLI installed successfully")


ZOTERO_CLI_BIN = "/home/user/.local/bin/cli-anything-zotero"
_ZOTERO_CLI_TARBALL = str(Path(__file__).resolve().parent.parent.parent / "cache" / "cli-anything-zotero.tar.gz")
LIBREOFFICE_CLI_BIN = "/home/user/.local/bin/cli-anything-libreoffice"
_LIBREOFFICE_CLI_TARBALL = str(Path(__file__).resolve().parent.parent.parent / "cache" / "cli-anything-libreoffice.tar.gz")
AUDACITY_CLI_BIN = "/home/user/.local/bin/cli-anything-audacity-live"
_AUDACITY_CLI_TARBALL = str(Path(__file__).resolve().parent.parent.parent / "cache" / "cli-anything-audacity-live.tar.gz")
_AUDACITY_CLICK_WHEEL = str(Path(__file__).resolve().parent.parent.parent / "cache" / "click-8.4.2-py3-none-any.whl")
GIMP_CLI_BIN = "/home/user/.local/bin/cli-anything-gimp"
_GIMP_CLI_TARBALL = str(Path(__file__).resolve().parent.parent.parent / "cache" / "cli-anything-gimp.tar.gz")
KDENLIVE_CLI_BIN = "/home/user/.local/bin/cli-anything-kdenlive"
_KDENLIVE_CLI_TARBALL = str(Path(__file__).resolve().parent.parent.parent / "cache" / "cli-anything-kdenlive.tar.gz")
KDENLIVE_CLI_REVISION = "xml-project-v2"
OBS_STUDIO_CLI_BIN = "/home/user/.local/bin/cli-anything-obs-studio"
_OBS_STUDIO_CLI_TARBALL = str(Path(__file__).resolve().parent.parent.parent / "cache" / "cli-anything-obs-studio.tar.gz")
GODOT_CLI_BIN = "/home/user/.local/bin/cli-anything-godot"
_GODOT_CLI_TARBALL = str(Path(__file__).resolve().parent.parent.parent / "cache" / "cli-anything-godot.tar.gz")
_GODOT_RUNTIME_ARCHIVE = str(Path(__file__).resolve().parent.parent.parent / "cache" / "Godot_v3.5.3-stable_x11.64.zip")
QGIS_CLI_BIN = "/home/user/.local/bin/cli-anything-qgis"
_QGIS_CLI_TARBALL = str(Path(__file__).resolve().parent.parent.parent / "cache" / "cli-anything-qgis.tar.gz")
_OBS_CLI_VENDOR_TARBALL = str(Path(__file__).resolve().parent.parent.parent / "cache" / "obs_cli_vendor_py310.tar.gz")


def _install_obs_cli_vendor(vm: VMHandle) -> bool:
    """Install bundled pure-Python CLI dependencies without VM network access."""
    if not Path(_OBS_CLI_VENDOR_TARBALL).exists():
        logger.warning("[rollout] offline CLI vendor archive not found: %s", _OBS_CLI_VENDOR_TARBALL)
        return False
    vm_tar = "/tmp/obs_cli_vendor_py310.tar.gz"
    user_site = "/home/user/.local/lib/python3.10/site-packages"
    if not vm.upload_file(_OBS_CLI_VENDOR_TARBALL, vm_tar):
        logger.warning("[rollout] failed to upload offline CLI vendor archive")
        return False
    result = vm.shell(f"mkdir -p {user_site} && tar xzf {vm_tar} -C {user_site}", wait=0.2)
    if result.get("returncode") != 0:
        logger.warning("[rollout] failed to unpack offline CLI vendor archive: %s", result.get("stderr", "")[-300:])
        return False
    return True


def _ensure_audacity_cli(vm: VMHandle) -> None:
    """Install the live Audacity CLI (mod-script-pipe driver) inside the VM.

    Idempotent: skips install if the binary already runs. The pipe itself is
    enabled separately by AudacityAdapter.prepare_seed_on_vm.
    """
    check = vm.shell(f"test -x {AUDACITY_CLI_BIN} && {AUDACITY_CLI_BIN} --help 2>&1 | head -1", wait=0)
    if "Usage:" in (check.get("stdout") or ""):
        return
    if not Path(_AUDACITY_CLI_TARBALL).exists():
        logger.warning(f"[rollout] Audacity CLI tarball not found: {_AUDACITY_CLI_TARBALL}")
        return
    if not Path(_AUDACITY_CLICK_WHEEL).exists():
        logger.warning(f"[rollout] Audacity click wheel not found: {_AUDACITY_CLICK_WHEEL}")
        return
    vm_tar = "/tmp/cli-anything-audacity-live.tar.gz"
    vm_click = "/tmp/click-8.4.2-py3-none-any.whl"
    vm_dir = "/home/user/CLI-Anything/audacity-live"
    user_site = "/home/user/.local/lib/python3.10/site-packages"
    user_bin = "/home/user/.local/bin"
    install_cmd = (
        f"rm -rf {vm_dir} {user_site}/cli_anything_audacity_live* && "
        f"mkdir -p {vm_dir} {user_site} {user_bin} && "
        f"tar xzf {vm_tar} -C {vm_dir} && "
        f"python3 -c \"import zipfile; zipfile.ZipFile('{vm_click}').extractall('{user_site}')\" && "
        f"cp -r {vm_dir}/cli_anything_audacity_live {user_site}/ && "
        "printf '%s\n' '#!/usr/bin/env python3' "
        "'from cli_anything_audacity_live.cli import main' "
        "'main()' "
        f"> {AUDACITY_CLI_BIN} && chmod +x {AUDACITY_CLI_BIN} && "
        f"sudo ln -sf {AUDACITY_CLI_BIN} /usr/local/bin/cli-anything-audacity-live 2>/dev/null || true; "
        f"{AUDACITY_CLI_BIN} --help >/tmp/audacity_cli_help.txt 2>&1 && echo INSTALLED"
    )
    old_timeout = vm.timeout
    vm.timeout = max(vm.timeout, 180)
    try:
        result = {"stdout": "", "stderr": "", "returncode": -1}
        for _attempt in range(12):
            if not vm.upload_file(_AUDACITY_CLI_TARBALL, vm_tar):
                time.sleep(3)
                continue
            if not vm.upload_file(_AUDACITY_CLICK_WHEEL, vm_click):
                time.sleep(3)
                continue
            result = vm.shell(install_cmd, wait=0.5)
            if "INSTALLED" in (result.get("stdout") or ""):
                logger.info("[rollout] Audacity live CLI installed")
                return
            check = vm.shell(f"test -x {AUDACITY_CLI_BIN} && {AUDACITY_CLI_BIN} --help 2>&1 | head -1", wait=0)
            if "Usage:" in (check.get("stdout") or ""):
                logger.info("[rollout] Audacity live CLI installed")
                return
            time.sleep(3)
        logger.warning(
            "[rollout] Audacity CLI install failed: "
            f"stdout={result.get('stdout', '')[-300:]} "
            f"stderr={result.get('stderr', '')[-300:]}"
        )
        raise RuntimeError("Audacity CLI install failed")
    finally:
        vm.timeout = old_timeout


def _ensure_gimp_cli(vm: VMHandle) -> None:
    """Install/check cli-anything-gimp inside the rollout VM."""
    check = vm.shell(
        f"test -x {GIMP_CLI_BIN} && {GIMP_CLI_BIN} --help 2>&1 | grep -q -- '--backend' && echo INSTALLED",
        wait=0,
    )
    if "INSTALLED" in (check.get("stdout") or ""):
        return
    if not Path(_GIMP_CLI_TARBALL).exists():
        logger.warning(f"[rollout] GIMP CLI tarball not found: {_GIMP_CLI_TARBALL}")
        return
    vm_tar = "/tmp/cli-anything-gimp.tar.gz"
    vm_dir = "/home/user/CLI-Anything/gimp/agent-harness"
    unpack_cmd = f"rm -rf {vm_dir} && mkdir -p {vm_dir} && tar xzf {vm_tar} -C {vm_dir}"
    install_cmd = (
        f"python3 -m pip install --user --force-reinstall --no-cache-dir {vm_dir}[pillow] "
        ">/tmp/gimp_cli_pip_install.log 2>&1 && "
        "python3 -m pip install --user --no-cache-dir numpy "
        ">/tmp/gimp_cli_numpy_install.log 2>&1 || true"
    )
    post_install_cmd = (
        f"{GIMP_CLI_BIN} --json live install-plugin >/tmp/gimp_cli_live_plugin_install.json 2>&1 || true; "
        f"test -x {GIMP_CLI_BIN} && {GIMP_CLI_BIN} --help 2>&1 | grep -q -- '--backend' && echo INSTALLED"
    )
    old_timeout = vm.timeout
    vm.timeout = max(vm.timeout, 240)
    try:
        result = {"stdout": "", "returncode": -1}
        for _attempt in range(3):
            if not vm.upload_file(_GIMP_CLI_TARBALL, vm_tar):
                time.sleep(3)
                continue
            result = vm.shell(unpack_cmd, wait=0.2)
            if result.get("returncode") != 0:
                time.sleep(2)
                continue
            result = vm.shell(install_cmd, wait=0.2)
            if result.get("returncode") != 0:
                verify_after_pip = vm.shell(
                    f"test -x {GIMP_CLI_BIN} && {GIMP_CLI_BIN} --help 2>&1 | grep -q -- '--backend' && echo INSTALLED",
                    wait=0,
                )
                if "INSTALLED" in (verify_after_pip.get("stdout") or ""):
                    logger.info("[rollout] GIMP CLI installed despite pip command disconnect")
                    return
                logger.warning(
                    "[rollout] GIMP CLI pip install attempt failed: "
                    f"stdout={result.get('stdout', '')[-200:]} stderr={result.get('stderr', '')[-200:]}"
                )
                time.sleep(2)
                continue
            result = vm.shell(post_install_cmd, wait=0.2)
            if "INSTALLED" in (result.get("stdout") or ""):
                logger.info("[rollout] GIMP CLI installed")
                return
        logger.warning(
            "[rollout] GIMP CLI install failed: "
            f"stdout={result.get('stdout', '')[-300:]}"
        )
    finally:
        vm.timeout = old_timeout


def _ensure_godot_cli(vm: VMHandle) -> None:
    """Install/check cli-anything-godot inside the rollout VM."""
    publish_cmd = (
        "export PATH=/home/user/.local/bin:$PATH; "
        f"test -x {GODOT_CLI_BIN} && "
        f"(echo password | sudo -S ln -sf {GODOT_CLI_BIN} /usr/local/bin/cli-anything-godot "
        ">/tmp/godot_cli_path.log 2>&1 || true) && "
        "(command -v cli-anything-godot >/dev/null 2>&1 || test -x /usr/local/bin/cli-anything-godot) && "
        "cli-anything-godot --help 2>&1 | head -1"
    )

    def _ready() -> bool:
        check = vm.shell(publish_cmd, wait=0.5)
        if "Usage:" in (check.get("stdout") or ""):
            feature_check = vm.shell(
                "python3 - <<'PY'\n"
                "import inspect\n"
                "from cli_anything.godot.core import script\n"
                "print('HAS_ATTACH' if 'attached_scene_resources' in inspect.getsource(script.write_script) else '')\n"
                "PY",
                wait=0.5,
            )
            return "HAS_ATTACH" in (feature_check.get("stdout") or "")
        direct = vm.shell(f"test -x {GODOT_CLI_BIN} && {GODOT_CLI_BIN} --help 2>&1 | head -1", wait=0.5)
        if "Usage:" in (direct.get("stdout") or ""):
            vm.shell(publish_cmd, wait=0.5)
            feature_check = vm.shell(
                "python3 - <<'PY'\n"
                "import inspect\n"
                "from cli_anything.godot.core import script\n"
                "print('HAS_ATTACH' if 'attached_scene_resources' in inspect.getsource(script.write_script) else '')\n"
                "PY",
                wait=0.5,
            )
            return "HAS_ATTACH" in (feature_check.get("stdout") or "")
        return False

    for _ in range(3):
        if _ready():
            return
        time.sleep(2)
    if not Path(_GODOT_CLI_TARBALL).exists():
        logger.warning(f"[rollout] Godot CLI tarball not found: {_GODOT_CLI_TARBALL}")
        return
    vm_tar = "/tmp/cli-anything-godot.tar.gz"
    vm_dir = "/home/user/CLI-Anything/godot/agent-harness"
    install_cmd = (
        f"rm -rf {vm_dir} && mkdir -p {vm_dir} && "
        f"tar xzf {vm_tar} -C {vm_dir} && "
        f"python3 -m pip install --user --no-deps --no-build-isolation --force-reinstall --no-cache-dir {vm_dir} 2>&1 | tail -10 && "
        f"test -x {GODOT_CLI_BIN} && echo INSTALLED"
    )
    old_timeout = vm.timeout
    vm.timeout = max(vm.timeout, 120)
    try:
        result = {"stdout": "", "returncode": -1}
        for _attempt in range(3):
            if not vm.upload_file(_GODOT_CLI_TARBALL, vm_tar):
                time.sleep(3)
                continue
            result = vm.shell(install_cmd, wait=2.0)
            # The VM HTTP server can disconnect while pip is still finishing.
            # Verify the executable directly before treating the install as failed.
            for _publish_attempt in range(8):
                if _ready():
                    logger.info("[rollout] Godot CLI installed and available on PATH")
                    return
                time.sleep(3)
            if "INSTALLED" in (result.get("stdout") or ""):
                logger.warning("[rollout] Godot CLI installed but did not become available on PATH")
        logger.warning(
            "[rollout] Godot CLI install failed: "
            f"stdout={result.get('stdout', '')[-500:]} stderr={result.get('stderr', '')[-500:]}"
        )
    finally:
        vm.timeout = old_timeout


def _ensure_qgis_cli(vm: VMHandle) -> None:
    """Install/check cli-anything-qgis inside the rollout VM."""
    publish_cmd = (
        "export PATH=/home/user/.local/bin:$PATH; "
        f"test -x {QGIS_CLI_BIN} && "
        f"(echo password | sudo -S ln -sf {QGIS_CLI_BIN} /usr/local/bin/cli-anything-qgis "
        ">/tmp/qgis_cli_path.log 2>&1 || true) && "
        "(command -v cli-anything-qgis >/dev/null 2>&1 || test -x /usr/local/bin/cli-anything-qgis) && "
        "cli-anything-qgis --help 2>&1 | head -1"
    )

    def _ready() -> bool:
        """Return True when the QGIS CLI is executable and published on PATH."""
        feature_probe = (
            f"{QGIS_CLI_BIN} layer label-buffer --help 2>&1 | grep -q -- 'R,G,B' && "
            f"{QGIS_CLI_BIN} layer category-visibility --help 2>&1 | grep -q -- '--hidden' && "
            f"{QGIS_CLI_BIN} layout add-legend --help 2>&1 | grep -q -- '--layout'"
        )
        check = vm.shell(publish_cmd, wait=0.5)
        if "Usage:" in (check.get("stdout") or ""):
            return bool(vm.shell(feature_probe, wait=0.5).get("ok"))
        direct = vm.shell(f"test -x {QGIS_CLI_BIN} && {QGIS_CLI_BIN} --help 2>&1 | head -1", wait=0.5)
        if "Usage:" in (direct.get("stdout") or ""):
            vm.shell(publish_cmd, wait=0.5)
            return bool(vm.shell(feature_probe, wait=0.5).get("ok"))
        return False

    for _ in range(3):
        if _ready():
            return
        time.sleep(2)
    # Desktop QGIS can be present without its Python bindings. The CLI cannot
    # operate in that image, so install the matching distro bindings first.
    pyqgis_probe = vm.shell("/usr/bin/python3 -c 'import qgis.core' >/dev/null 2>&1", wait=0)
    if not pyqgis_probe.get("ok"):
        install_bindings = vm.shell(
            "echo password | sudo -S apt-get update -qq && "
            "echo password | sudo -S DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-qgis",
            wait=2.0,
        )
        if not install_bindings.get("ok"):
            logger.warning("[rollout] unable to install python3-qgis: %s", install_bindings.get("stderr", "")[-500:])
    if not Path(_QGIS_CLI_TARBALL).exists():
        logger.warning(f"[rollout] QGIS CLI tarball not found: {_QGIS_CLI_TARBALL}")
        return
    vm_tar = "/tmp/cli-anything-qgis.tar.gz"
    vm_dir = "/home/user/CLI-Anything/qgis/agent-harness"
    install_cmd = (
        f"rm -rf {vm_dir} && mkdir -p {vm_dir} && "
        f"tar xzf {vm_tar} -C {vm_dir} && "
        f"python3 -m pip install --user --no-deps --no-build-isolation --force-reinstall --no-cache-dir {vm_dir} 2>&1 | tail -10 && "
        f"test -x {QGIS_CLI_BIN} && echo INSTALLED"
    )
    # The pip console script is tied to the rollout Python, which often cannot
    # import distro PyQGIS. Replace it with a wrapper using a Python that can.
    wrapper_cmd = (
        "QGIS_PY=''; "
        "for candidate in /usr/bin/python3 /usr/bin/python3.*; do "
        "test -x \"$candidate\" && \"$candidate\" -c 'import qgis.core' >/dev/null 2>&1 "
        "&& QGIS_PY=\"$candidate\" && break; done; "
        "test -n \"$QGIS_PY\" || exit 1; "
        f"printf '#!/bin/sh\\nexport PYTHONPATH={vm_dir}:$PYTHONPATH\\nexec \"%s\" -m cli_anything.qgis.qgis_cli \"$@\"\\n' "
        f"\"$QGIS_PY\" > {QGIS_CLI_BIN}; "
        f"chmod +x {QGIS_CLI_BIN}"
    )
    old_timeout = vm.timeout
    vm.timeout = max(vm.timeout, 120)
    try:
        result = {"stdout": "", "stderr": "", "returncode": -1}
        for _attempt in range(3):
            if not vm.upload_file(_QGIS_CLI_TARBALL, vm_tar):
                time.sleep(3)
                continue
            result = vm.shell(install_cmd, wait=2.0)
            vm.shell(wrapper_cmd, wait=0.5)
            # The VM HTTP server sometimes disconnects while pip is still
            # finishing successfully. Verify the executable regardless of the
            # install command's stdout before deciding the install failed.
            for _publish_attempt in range(8):
                if _ready():
                    logger.info("[rollout] QGIS CLI installed and available on PATH")
                    return
                time.sleep(3)
            if "INSTALLED" in (result.get("stdout") or ""):
                logger.warning("[rollout] QGIS CLI installed but did not become available on PATH")
        logger.warning(
            "[rollout] QGIS CLI install failed: "
            f"stdout={result.get('stdout', '')[-500:]} stderr={result.get('stderr', '')[-500:]}"
        )
    finally:
        vm.timeout = old_timeout


def _ensure_kdenlive_cli(vm: VMHandle) -> None:
    """Install/check cli-anything-kdenlive inside the rollout VM."""
    marker = "/tmp/kdenlive_cli_rollout_revision"
    publish_cmd = (
        f"test -x {KDENLIVE_CLI_BIN} && "
        f"(echo password | sudo -S ln -sf {KDENLIVE_CLI_BIN} /usr/local/bin/cli-anything-kdenlive "
        ">/tmp/kdenlive_cli_path.log 2>&1 || true) && "
        "command -v cli-anything-kdenlive >/dev/null 2>&1 && "
        "cli-anything-kdenlive --help 2>&1 | head -1"
    )
    check = vm.shell(
        f"test \"$(cat {marker} 2>/dev/null)\" = {shlex.quote(KDENLIVE_CLI_REVISION)} && {publish_cmd}",
        wait=0,
    )
    if check.get("returncode") == 0 and "Usage:" in (check.get("stdout") or ""):
        return
    if not Path(_KDENLIVE_CLI_TARBALL).exists():
        check = vm.shell(publish_cmd, wait=0)
        if "Usage:" in (check.get("stdout") or ""):
            return
        logger.warning(f"[rollout] Kdenlive CLI tarball not found: {_KDENLIVE_CLI_TARBALL}")
        return
    vm_tar = "/tmp/cli-anything-kdenlive.tar.gz"
    vm_dir = "/home/user/CLI-Anything/kdenlive/agent-harness"
    install_cmd = (
        f"rm -rf {vm_dir} && mkdir -p {vm_dir} && "
        f"tar xzf {vm_tar} -C {vm_dir} && "
        f"python3 -m pip install --user --force-reinstall --no-cache-dir {vm_dir} 2>&1 | tail -10 && "
        "user_site=$(python3 -c 'import site; print(site.getusersitepackages())') && "
        "mkdir -p \"$user_site/cli_anything\" && "
        "rm -rf \"$user_site/cli_anything/kdenlive\" && "
        f"cp -a {vm_dir}/cli_anything/kdenlive \"$user_site/cli_anything/kdenlive\" && "
        f"test -x {KDENLIVE_CLI_BIN} && echo INSTALLED"
    )
    old_timeout = vm.timeout
    vm.timeout = max(vm.timeout, 120)
    try:
        result = {"stdout": "", "returncode": -1}
        for _attempt in range(3):
            if not vm.upload_file(_KDENLIVE_CLI_TARBALL, vm_tar):
                time.sleep(3)
                continue
            result = vm.shell(install_cmd, wait=0.5)
            if "INSTALLED" in (result.get("stdout") or ""):
                published = vm.shell(publish_cmd, wait=0.5)
                if "Usage:" in (published.get("stdout") or ""):
                    vm.shell(f"printf %s {shlex.quote(KDENLIVE_CLI_REVISION)} > {marker}", wait=0)
                    logger.info("[rollout] Kdenlive CLI installed and available on PATH")
                    return
                logger.warning(
                    "[rollout] Kdenlive CLI installed but bare command is unavailable: "
                    f"stdout={published.get('stdout', '')[-300:]} stderr={published.get('stderr', '')[-300:]}"
                )
                return
        logger.warning(
            "[rollout] Kdenlive CLI install failed: "
            f"stdout={result.get('stdout', '')[-300:]}"
        )
    finally:
        vm.timeout = old_timeout


def _ensure_godot_runtime(vm: VMHandle) -> None:
    """Install the cached Godot 3 editor into a fresh rollout VM."""
    check = vm.shell("command -v godot3 || command -v godot", wait=0)
    if (check.get("stdout") or "").strip():
        return
    if not Path(_GODOT_RUNTIME_ARCHIVE).exists():
        raise RuntimeError(f"Godot runtime archive is missing: {_GODOT_RUNTIME_ARCHIVE}")
    vm_archive = "/tmp/Godot_v3.5.3-stable_x11.64.zip"
    if not vm.upload_file(_GODOT_RUNTIME_ARCHIVE, vm_archive):
        raise RuntimeError("Failed to upload cached Godot runtime to the VM")
    install = (
        "runtime_dir=/home/user/.local/share/godot3; "
        "rm -rf \"$runtime_dir\" && mkdir -p \"$runtime_dir\" /home/user/.local/bin && "
        f"unzip -qo {shlex.quote(vm_archive)} -d \"$runtime_dir\" && "
        "binary=$(find \"$runtime_dir\" -maxdepth 1 -type f -name 'Godot_*' | head -1) && "
        "test -n \"$binary\" && chmod +x \"$binary\" && "
        "ln -sf \"$binary\" /home/user/.local/bin/godot3 && "
        "/home/user/.local/bin/godot3 --version"
    )
    result = vm.shell(install, wait=0.5)
    if not result.get("ok"):
        raise RuntimeError(
            "Godot runtime installation failed: "
            f"stdout={result.get('stdout', '')[-500:]} stderr={result.get('stderr', '')[-500:]}"
        )
    logger.info("[rollout] Godot runtime installed from cached archive")


def _ensure_obs_studio_cli(vm: VMHandle) -> None:
    """Install/check cli-anything-obs-studio inside the rollout VM."""
    check = vm.shell(f"test -x {OBS_STUDIO_CLI_BIN} && {OBS_STUDIO_CLI_BIN} --help 2>&1 | head -1", wait=0)
    if "Usage:" in (check.get("stdout") or ""):
        return
    if not Path(_OBS_STUDIO_CLI_TARBALL).exists():
        logger.warning(f"[rollout] OBS Studio CLI tarball not found: {_OBS_STUDIO_CLI_TARBALL}")
        return
    vm_tar = "/tmp/cli-anything-obs-studio.tar.gz"
    vm_dir = "/home/user/CLI-Anything/obs-studio/agent-harness"
    install_cmd = (
        f"rm -rf {vm_dir} && mkdir -p {vm_dir} && "
        f"tar xzf {vm_tar} -C {vm_dir} && "
        f"python3 -m pip install --user --no-deps --no-build-isolation --force-reinstall --no-cache-dir {vm_dir} 2>&1 | tail -10 && "
        f"test -x {OBS_STUDIO_CLI_BIN} && echo INSTALLED"
    )
    old_timeout = vm.timeout
    vm.timeout = max(vm.timeout, 120)
    try:
        if not _install_obs_cli_vendor(vm):
            return
        result = {"stdout": "", "returncode": -1}
        for _attempt in range(3):
            if not vm.upload_file(_OBS_STUDIO_CLI_TARBALL, vm_tar):
                time.sleep(3)
                continue
            result = vm.shell(install_cmd, wait=0.5)
            if "INSTALLED" in (result.get("stdout") or ""):
                logger.info("[rollout] OBS Studio CLI installed")
                return
        logger.warning(
            "[rollout] OBS Studio CLI install failed: "
            f"stdout={result.get('stdout', '')[-300:]}"
        )
    finally:
        vm.timeout = old_timeout


def _ensure_zotero_cli(vm: VMHandle) -> None:
    """Install/check Zotero CLI harness inside the rollout VM."""
    # Probe the user-installed binary directly. /usr/local/bin in the base VM
    # may contain an older harness with a different command tree.
    probe_cmd = (
        f"test -x {ZOTERO_CLI_BIN} && "
        f"{ZOTERO_CLI_BIN} collection export --help 2>&1 | grep -q -- '--output' && "
        f"{ZOTERO_CLI_BIN} item export --help 2>&1 | grep -q -- '--output'"
    )
    check = vm.shell(f"{probe_cmd} && echo ALREADY_INSTALLED", wait=0.5)
    if "ALREADY_INSTALLED" in (check.get("stdout") or ""):
        return

    # Upload tarball and install
    vm_tar_path = "/tmp/cli-anything-zotero.tar.gz"
    vm_install_dir = "/home/user/CLI-Anything/zotero/agent-harness"

    if not Path(_ZOTERO_CLI_TARBALL).exists():
        logger.warning(f"[rollout] Zotero CLI tarball not found: {_ZOTERO_CLI_TARBALL}")
        return

    install_cmd = (
        f"rm -rf {vm_install_dir} && mkdir -p {vm_install_dir} && "
        f"tar xzf {vm_tar_path} -C {vm_install_dir} && "
        f"python3 -m pip install --user --no-deps --no-build-isolation --force-reinstall --no-cache-dir {vm_install_dir} 2>&1 | tail -5 && "
        f"test -x {ZOTERO_CLI_BIN} && echo INSTALLED"
    )
    old_timeout = vm.timeout
    vm.timeout = max(vm.timeout, 120)
    try:
        result = {"stdout": "", "stderr": "", "returncode": -1}
        for _attempt in range(3):
            if not vm.upload_file(_ZOTERO_CLI_TARBALL, vm_tar_path):
                time.sleep(3)
                continue
            result = vm.shell(install_cmd, wait=0.5)
            ready = vm.shell(probe_cmd, wait=0.5)
            if "INSTALLED" in (result.get("stdout") or "") and ready.get("ok"):
                logger.info("[rollout] Zotero CLI installed successfully")
                return
            # VM HTTP can disconnect while pip is completing. Verify before
            # treating the request failure as an unavailable CLI.
            check = vm.shell(f"{probe_cmd} && echo INSTALLED", wait=0.5)
            if "INSTALLED" in (check.get("stdout") or ""):
                logger.info("[rollout] Zotero CLI installed and feature-verified after VM disconnect")
                return
            time.sleep(3)
    finally:
        vm.timeout = old_timeout
    if "INSTALLED" not in (result.get("stdout") or ""):
        logger.warning(
            "[rollout] Zotero CLI install failed: "
            f"rc={result.get('returncode')} stdout={result.get('stdout', '')[-300:]} "
            f"stderr={result.get('stderr', '')[-300:]}"
        )


def _import_zotero_seed_via_gui(vm: VMHandle, source_path: str) -> bool:
    """Import a task seed through the Zotero 9 wizard and commit it."""
    script = (
        "import pyautogui, time\n"
        # Zotero 9's connector import endpoint only stages an import session.
        # The first-run wizard has stable button geometry at the OSWorld VM
        # resolution; explicit clicks avoid focus drifting to the library pane.
        "pyautogui.hotkey('ctrl', 'shift', 'i')\n"
        "time.sleep(2)\n"
        "pyautogui.click(1224, 787)\n"  # Next: A file
        "time.sleep(3)\n"
        "pyautogui.hotkey('ctrl', 'l')\n"
        "time.sleep(1)\n"
        f"pyautogui.write({source_path!r}, interval=0.02)\n"
        "pyautogui.press('enter')\n"
        "time.sleep(2)\n"
        # Confirm file chooser, then proceed through Options and Import Complete.
        "pyautogui.press('enter')\n"
        "time.sleep(4)\n"
        "pyautogui.click(1224, 787)\n"  # Next: Options
        "time.sleep(12)\n"
        "pyautogui.click(1224, 787)\n"  # Finish: Import Complete
        "time.sleep(10)\n"
    )
    # The wizard action itself sleeps for more than the normal 30s VM HTTP
    # timeout. Do not return early while the VM continues importing in the
    # background, otherwise the caller can immediately re-open the wizard and
    # observe an empty SQLite library.
    old_timeout = vm.timeout
    vm.timeout = max(old_timeout, 120)
    try:
        return bool(vm.gui(script, wait=1.0).get("ok"))
    finally:
        vm.timeout = old_timeout


def _zotero_seed_title(seed_path: str) -> str:
    """Extract one BibTeX title for post-import readiness validation."""
    try:
        source = Path(seed_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    match = re.search(r"^\s*title\s*=\s*\{(.+)$", source, flags=re.IGNORECASE | re.MULTILINE)
    if not match:
        return ""
    title = re.sub(r"[{}]", "", match.group(1)).strip()
    title = re.sub(r",\s*$", "", title)
    return title


def _zotero_import_state(vm: VMHandle, seed_title: str) -> dict:
    """Return a successful query result once the Zotero seed is visible."""
    if seed_title:
        found = vm.shell(
            "export PATH=/home/user/.local/bin:$PATH; "
            f"cli-anything-zotero item find {shlex.quote(seed_title)}",
            wait=2.0,
        )
        if found.get("ok") and found.get("stdout", "").strip() not in ("", "[]"):
            return found

    # A BibTeX title can be normalized differently by Zotero's SQLite
    # backend. The profile was reset before import, so any item is sufficient
    # setup evidence when exact title lookup is unavailable.
    return vm.shell(
        "export PATH=/home/user/.local/bin:$PATH; "
        "cli-anything-zotero item list | head -1",
        wait=2.0,
    )


def _import_zotero_seed_and_wait(
    vm: VMHandle,
    source_path: str,
    seed_title: str,
    import_attempts: int = 3,
    settle_attempts: int = 5,
) -> dict:
    """Import a Zotero seed without overlapping wizard runs during SQLite settle."""
    imported: dict = {"ok": False, "stdout": ""}
    for _import_attempt in range(import_attempts):
        _import_zotero_seed_via_gui(vm, source_path)
        for _settle_attempt in range(settle_attempts):
            imported = _zotero_import_state(vm, seed_title)
            if imported.get("ok") and imported.get("stdout", "").strip() not in ("", "[]"):
                return imported
            time.sleep(3)
    return imported


def _ensure_libreoffice_cli(vm: VMHandle) -> None:
    """Install the current LibreOffice CLI harness inside the rollout VM.

    The base VM may already contain an older cli-anything-libreoffice package
    that only understands .lo-cli.json projects. Always reinstall the cached
    tarball so ODT-backed/UNO-backed commands are available.
    """
    vm_tar_path = "/tmp/cli-anything-libreoffice.tar.gz"
    vm_install_dir = "/home/user/CLI-Anything/libreoffice/agent-harness"

    if not Path(_LIBREOFFICE_CLI_TARBALL).exists():
        logger.warning(f"[rollout] LibreOffice CLI tarball not found: {_LIBREOFFICE_CLI_TARBALL}")
        return

    install_cmd = (
        f"rm -rf {vm_install_dir} && "
        f"mkdir -p {vm_install_dir} && "
        f"tar xzf {vm_tar_path} -C {vm_install_dir} && "
        f"python3 -m pip install --user --force-reinstall --no-cache-dir {vm_install_dir} 2>&1 | tail -20 && "
        f"chmod +x {LIBREOFFICE_CLI_BIN} 2>/dev/null || true; "
        f"test -x {LIBREOFFICE_CLI_BIN} && "
        "python3 -c \"import inspect, cli_anything.libreoffice.core.document as d; "
        "src=inspect.getsource(d.open_document); assert 'is_odf_path' in src\" && "
        "echo INSTALLED"
    )
    verify_cmd = (
        f"test -x {LIBREOFFICE_CLI_BIN} && "
        "python3 -c \"import inspect, cli_anything.libreoffice.core.document as d; "
        "src=inspect.getsource(d.open_document); assert 'is_odf_path' in src\" && "
        "echo INSTALLED"
    )
    old_timeout = vm.timeout
    vm.timeout = max(vm.timeout, 120)
    try:
        result = {"stdout": "", "stderr": "", "returncode": -1}
        for attempt in range(3):
            ok = vm.upload_file(_LIBREOFFICE_CLI_TARBALL, vm_tar_path)
            if not ok:
                logger.warning("[rollout] Failed to upload LibreOffice CLI tarball")
                time.sleep(3)
                continue
            result = vm.shell(install_cmd, wait=0.5)
            if "INSTALLED" in (result.get("stdout") or ""):
                break
            verify = vm.shell(verify_cmd, wait=0.5)
            if "INSTALLED" in (verify.get("stdout") or ""):
                result = verify
                break
            logger.warning(
                "[rollout] LibreOffice CLI install attempt %s failed: "
                "rc=%s stdout=%s stderr=%s",
                attempt + 1,
                result.get("returncode"),
                (result.get("stdout") or "")[-300:],
                (result.get("stderr") or "")[-300:],
            )
            time.sleep(5)
    finally:
        vm.timeout = old_timeout
    if "INSTALLED" not in (result.get("stdout") or ""):
        logger.warning(
            "[rollout] LibreOffice CLI install failed: "
            f"rc={result.get('returncode')} stdout={result.get('stdout', '')[-300:]} "
            f"stderr={result.get('stderr', '')[-300:]}"
        )
    else:
        logger.info("[rollout] LibreOffice CLI installed successfully")


BROWSER_CLI_BIN = "/home/user/.local/bin/cli-anything-browser"
BROWSER_HARNESS_DIR_VM = "/home/user/CLI-Anything/browser/agent-harness"
BROWSER_CHROME_PROFILE_VM = "/home/user/.chrome-domshell-profile"
BROWSER_TOKEN_FILE_VM = "/home/user/.domshell-token"
_BROWSER_PROFILE_TARBALL = str(
    Path(__file__).resolve().parent.parent.parent / "cache" / "chrome_domshell_profile.tar.gz"
)
_BROWSER_TOKEN_FILE = str(
    Path(__file__).resolve().parent.parent.parent / "cache" / "domshell-token.txt"
)


def _ensure_browser_cli(vm: VMHandle) -> None:
    """Provision the cli-anything-browser harness, Chrome DOMShell profile, and token.

    Three steps, each idempotent:
      1. pip install the harness source already shipped inside the qcow2.
      2. Restore the Chrome user-data-dir containing the DOMShell extension
         (tarballed locally at cache/chrome_domshell_profile.tar.gz).
      3. Write the persistent DOMSHELL_TOKEN string to ~/.domshell-token.

    The profile tarball and token file are produced once by the human operator
    (install DOMShell extension into a throwaway Chrome profile, copy the token
    shown by the extension popup, tar the profile dir). After that this hook
    runs unattended.
    """
    # 1. cli-anything-browser harness
    check = vm.shell(f"{BROWSER_CLI_BIN} --help 2>&1", wait=0.5)
    check_stdout = check.get("stdout") or ""
    if ("Usage:" not in check_stdout
            or "ModuleNotFoundError" in check_stdout
            or "ImportError" in check_stdout):
        logger.info("[rollout] cli-anything-browser not working, installing from %s", BROWSER_HARNESS_DIR_VM)
        install_cmd = (
            f"pip install --user --force-reinstall --no-cache-dir "
            f"{BROWSER_HARNESS_DIR_VM} 2>&1 | tail -10"
        )
        old_timeout = vm.timeout
        vm.timeout = max(vm.timeout, 120)
        try:
            vm.shell(install_cmd, wait=0.5)
        finally:
            vm.timeout = old_timeout
        verify = vm.shell(f"{BROWSER_CLI_BIN} --help 2>&1", wait=0.5)
        if "Usage:" not in (verify.get("stdout") or ""):
            logger.warning(
                "[rollout] cli-anything-browser install failed: stdout=%s",
                (verify.get("stdout") or "")[-300:],
            )
        else:
            logger.info("[rollout] cli-anything-browser installed")

    # 2. Chrome DOMShell profile
    profile_check = vm.shell(
        f"test -d {BROWSER_CHROME_PROFILE_VM}/Default && echo PROFILE_OK",
        wait=0.5,
    )
    if "PROFILE_OK" not in (profile_check.get("stdout") or ""):
        if not Path(_BROWSER_PROFILE_TARBALL).exists():
            logger.warning(
                "[rollout] Chrome DOMShell profile tarball missing: %s "
                "(prepare it by installing the DOMShell extension into a Chrome "
                "user-data-dir then tarballing the directory)",
                _BROWSER_PROFILE_TARBALL,
            )
        else:
            vm_tar_path = "/tmp/chrome_domshell_profile.tar.gz"
            uploaded = vm.upload_file(_BROWSER_PROFILE_TARBALL, vm_tar_path)
            if not uploaded:
                logger.warning("[rollout] Failed to upload Chrome DOMShell profile tarball")
            else:
                extract_cmd = (
                    f"rm -rf {BROWSER_CHROME_PROFILE_VM} && "
                    f"mkdir -p {BROWSER_CHROME_PROFILE_VM} && "
                    f"tar xzf {vm_tar_path} -C {BROWSER_CHROME_PROFILE_VM} && "
                    f"test -d {BROWSER_CHROME_PROFILE_VM}/Default && echo PROFILE_OK"
                )
                old_timeout = vm.timeout
                vm.timeout = max(vm.timeout, 60)
                try:
                    res = vm.shell(extract_cmd, wait=0.5)
                finally:
                    vm.timeout = old_timeout
                if "PROFILE_OK" not in (res.get("stdout") or ""):
                    logger.warning(
                        "[rollout] Chrome DOMShell profile extract failed: %s",
                        (res.get("stdout") or "")[-300:],
                    )
                else:
                    logger.info("[rollout] Chrome DOMShell profile restored")

    # 3. DOMSHELL_TOKEN persistent file
    token_check = vm.shell(
        f"test -s {BROWSER_TOKEN_FILE_VM} && echo TOKEN_OK",
        wait=0.5,
    )
    if "TOKEN_OK" not in (token_check.get("stdout") or ""):
        if not Path(_BROWSER_TOKEN_FILE).exists():
            logger.warning(
                "[rollout] DOMShell token file missing: %s "
                "(write the token shown by the DOMShell extension popup into this file)",
                _BROWSER_TOKEN_FILE,
            )
        else:
            uploaded = vm.upload_file(_BROWSER_TOKEN_FILE, BROWSER_TOKEN_FILE_VM)
            if not uploaded:
                logger.warning("[rollout] Failed to upload DOMShell token file")
            else:
                vm.shell(f"chmod 600 {BROWSER_TOKEN_FILE_VM}", wait=0.2)
                logger.info("[rollout] DOMShell token provisioned")


def _scored_result_path(task_pkg: dict, fallback: str = "") -> str:
    """Choose the persistent artifact path produced by the task."""
    expected = task_pkg.get("expected")
    if isinstance(expected, dict):
        for key in ("export_vm_path", "output_vm_path", "image_vm_path"):
            value = expected.get(key)
            if isinstance(value, str) and value:
                return value
        file_exists = expected.get("file_exists")
        if isinstance(file_exists, str) and file_exists:
            return file_exists
        if isinstance(file_exists, list):
            for value in file_exists:
                if isinstance(value, str) and value:
                    return value
    result_path = task_pkg.get("result_vm_path")
    if isinstance(result_path, str) and result_path:
        return result_path
    return fallback


def _run_vlm_judge(
    traj_path: str,
    instruction: str,
    judge_model: str,
    judge_api_key: str,
    judge_base_url: str,
    result_dir: str,
) -> tuple[float, str, dict]:
    """Run VLM judge on a trajectory file. Returns (score, reason)."""
    traj_entries = []
    try:
        with open(traj_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    traj_entries.append(json.loads(line))
    except FileNotFoundError:
        return 0.0, "traj.jsonl not found", {}

    if not traj_entries:
        return 0.0, "empty trajectory", {}

    score, reason, usage = vlm_judge_trajectory(
        instruction=instruction,
        traj_entries=traj_entries,
        model=judge_model,
        api_key=judge_api_key,
        base_url=judge_base_url,
        screenshots_dir=os.path.join(result_dir, "screenshots"),
    )

    # Save judge result
    judge_result = {"vlm_score": score, "vlm_reason": reason, "usage": usage}
    judge_path = os.path.join(result_dir, "vlm_judge.json")
    with open(judge_path, "w", encoding="utf-8") as f:
        json.dump(judge_result, f, ensure_ascii=False, indent=2)

    return score, reason, usage


def _replace_images_with_paths(messages: list[dict], result_dir: str, step_num: int) -> list[dict]:
    """Deep-copy messages, replacing base64 image_url with saved file paths in msg_images/ subfolder."""
    msg_images_dir = os.path.join(result_dir, "msg_images")
    os.makedirs(msg_images_dir, exist_ok=True)
    img_counter = 0
    out = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            new_content = []
            for item in content:
                if item.get("type") == "image_url":
                    url = item.get("image_url", {}).get("url", "")
                    if url.startswith("data:image/"):
                        img_counter += 1
                        fname = f"step_{step_num}_img{img_counter}.png"
                        fpath = os.path.join(msg_images_dir, fname)
                        _, b64data = url.split(",", 1)
                        with open(fpath, "wb") as imgf:
                            imgf.write(base64.b64decode(b64data))
                        new_content.append({"type": "image_url", "image_url": {"url": f"msg_images/{fname}"}})
                    else:
                        new_content.append(item)
                else:
                    new_content.append(item)
            out.append({"role": msg["role"], "content": new_content})
        else:
            out.append({"role": msg["role"], "content": content or ""})
        if "reasoning_content" in msg:
            out[-1]["reasoning_content"] = msg["reasoning_content"]
    return out


def _sft_response_parts(response: object) -> tuple[str, str]:
    """Normalize string and dict agent responses for the common SFT writer."""
    if isinstance(response, dict):
        return str(response.get("content", "") or ""), str(response.get("reasoning_content", "") or "")
    text = "" if response is None else str(response)
    thought_match = re.match(r"^<([^>/]+)>\s*(.*?)\s*</\1>(.*)$", text, flags=re.DOTALL)
    if thought_match and "think" in thought_match.group(1).lower():
        return thought_match.group(3), thought_match.group(2)
    return text, ""


def run_one_attempt(
    agent,
    env: VMEnvAdapter,
    task_pkg: dict,
    result_dir: str,
    max_steps: int,
    sleep_after_step: float,
    working_file_vm_path: str = "",
    judge_mode: str = "vlm",
    judge_model: str = "",
    judge_api_key: str = "",
    judge_base_url: str = "",
    disable_task_guidance: bool = False,
    prompt_cli_tools: list[dict] | None = None,
) -> float:
    """Run one rollout attempt. Returns evaluation score."""
    os.makedirs(result_dir, exist_ok=True)
    instruction = task_instruction(task_pkg)
    task_guidance = None if disable_task_guidance else (task_pkg.get("task_guidance") or None)
    cli_steps = [] if disable_task_guidance else (task_pkg.get("cli_steps") if isinstance(task_pkg.get("cli_steps"), list) else [])
    is_gpt_agent = GPT54Agent is not None and isinstance(agent, GPT54Agent)
    related_apps = [str(app).lower() for app in task_pkg.get("related_apps", []) if isinstance(app, str)]
    is_drawio = "drawio" in related_apps
    is_kdenlive = "kdenlive" in related_apps
    is_gimp = "gimp" in related_apps
    is_vlc = "vlc" in related_apps
    is_godot = "godot" in related_apps or str(task_pkg.get("app", "")).lower() == "godot"
    is_qgis = "qgis" in related_apps or str(task_pkg.get("app", "")).lower() == "qgis"
    is_musescore = "musescore" in related_apps or str(task_pkg.get("app", "")).lower() == "musescore"
    libreoffice_app = next((app for app in related_apps if app == "libreoffice" or app.startswith("libreoffice_")), "")
    is_libreoffice = bool(libreoffice_app)
    if is_libreoffice:
        task_guidance = _sanitize_libreoffice_guidance(task_guidance)
    if task_pkg.get("light_setup_spec", {}).get("app_launch") and not disable_task_guidance:
        result_vm_path = str(working_file_vm_path or task_pkg.get("result_vm_path", "") or "")
        scored_result_vm_path = str(task_pkg.get("result_vm_path", "") or result_vm_path)
        export_vm_path = ""
        expected = task_pkg.get("expected")
        if isinstance(expected, dict):
            export_value = expected.get("export_vm_path")
            if isinstance(export_value, str):
                export_vm_path = export_value
        # Detect if instruction asks to create a new file (different from seed)
        _instruction_lower = instruction.lower()
        _creates_new_file = is_drawio and bool(re.search(
            r"create\s+(?:a\s+)?(?:new\s+)?(?:draw\.?io\s+)?(?:file|diagram)",
            _instruction_lower,
        ))
        target_drawio_vm_path = _instruction_file_path(instruction, ".drawio") if is_drawio else ""
        if _creates_new_file:
            target_drawio_vm_path = target_drawio_vm_path or result_vm_path
            setup_hint = (
                f"The seed diagram is open in draw.io for reference, but this task requires creating a new file. "
                f"Open seed draw.io project path: `{result_vm_path}`. "
                f"Target draw.io file path from the task instruction: `{target_drawio_vm_path}`."
            )
        elif is_libreoffice:
            if libreoffice_app == "libreoffice_calc" or result_vm_path.endswith((".ods", ".xlsx", ".xls", ".csv")):
                setup_hint = (
                    "The required LibreOffice Calc seed spreadsheet is already open at the start of the task. "
                    "Do not spend steps opening LibreOffice, searching for the file, or looking for project sidecar files; "
                    "never use File > Open or a file picker for the seed. If the Calc window is hidden, use Alt-Tab or click the existing Calc window/icon once. "
                    f"begin by editing the open spreadsheet. Current ODS-backed CLI project path: `{result_vm_path}`. "
                    f"For CLI, use full commands like `{LIBREOFFICE_CLI_BIN} --json --project \"{result_vm_path}\" calc list-sheets`, "
                    f"`{LIBREOFFICE_CLI_BIN} --json --project \"{result_vm_path}\" calc get-cell A1 --sheet 0`, "
                    f"`{LIBREOFFICE_CLI_BIN} --json --project \"{result_vm_path}\" calc set-cell D2 \"=B2*C2\" --sheet 0 --formula \"=B2*C2\"`, "
                    f"`{LIBREOFFICE_CLI_BIN} --json --project \"{result_vm_path}\" calc add-sheet --name Summary`, "
                    f"or `{LIBREOFFICE_CLI_BIN} --json --project \"{result_vm_path}\" document save`. "
                    "Do not pass `--position` to `calc add-sheet`; it appends a sheet. "
                    "Do not guess sheet indexes for cell edits or renames; list sheets first if the index is not obvious. "
                    "Do not delete sheets, reload, or revert after successful edits."
                )
            elif libreoffice_app == "libreoffice_impress" or result_vm_path.endswith((".odp", ".pptx", ".ppt")):
                setup_hint = (
                    "The required LibreOffice Impress seed presentation is already open at the start of the task. "
                    "Do not spend steps opening LibreOffice, searching for the file, or looking for project sidecar files; "
                    "never use File > Open or a file picker for the seed. If the Impress window is hidden, use Alt-Tab or click the existing Impress window/icon once. "
                    f"begin by editing the open presentation. Current ODP-backed CLI project path: `{result_vm_path}`. "
                    f"For CLI, use full commands like `{LIBREOFFICE_CLI_BIN} --json --project \"{result_vm_path}\" impress list-slides`, "
                    f"`{LIBREOFFICE_CLI_BIN} --json --project \"{result_vm_path}\" impress add-slide --title \"My Title\" --content \"My content\"`, "
                    f"`{LIBREOFFICE_CLI_BIN} --json --project \"{result_vm_path}\" impress set-content 0 --title \"New Title\"`, "
                    f"`{LIBREOFFICE_CLI_BIN} --json --project \"{result_vm_path}\" impress add-element 1 --type text --text \"Note\"`, "
                    f"or `{LIBREOFFICE_CLI_BIN} --json --project \"{result_vm_path}\" document save`. "
                    "Do not pass `--position` to `impress add-slide`; it appends a slide at the end. "
                    "Slide indexes are 0-based; if the target index is not obvious, run `impress list-slides` first. "
                    "Do not remove or reorder slides, reload, or revert after successful edits."
                )
            else:
                setup_hint = (
                    "The required LibreOffice seed document is already open at the start of the task. "
                    "Do not spend steps opening LibreOffice, searching for the file, or looking for project sidecar files; "
                    "begin by editing the open document. "
                    "For CLI, use only listed registry aliases in ```cli blocks, such as `libreoffice_writer_list`, "
                    "`libreoffice_writer_table_list`, `libreoffice_writer_table_insert_row`, `libreoffice_writer_table_set_cell`, "
                    "`libreoffice_writer_table_set_row_background`, or `libreoffice_document_save`; the runner expands them to the current open document path. "
                    "Use CLI for structure inspection, precise Writer table row/cell/background edits, append-at-end edits, saving, and export. "
                    "Do not call raw cli-anything-libreoffice commands, `document json`, or unlisted LibreOffice subcommands. "
                    "Do not guess numeric `--position` indexes for precise insertion; if exact placement after visible content is needed, use the GUI. "
                    "Do not reload/revert after every successful CLI edit."
                )
        elif is_kdenlive:
            project_vm_path = str(
                working_file_vm_path
                or task_pkg.get("prepared_cli_project_path", "")
                or task_pkg.get("metadata", {}).get("prepared_cli_project_path", "")
                or ""
            )
            setup_hint = (
                "The Kdenlive GUI is open on the prepared project; use CLI when it is the most reliable way to edit that project file. "
                "Do not spend steps importing the video through the GUI, opening file pickers, or creating a blank project. "
                f"Use the prepared Kdenlive project file: `{project_vm_path}`. "
                f"Use either `cli-anything-kdenlive` or `{KDENLIVE_CLI_BIN}`; both should be available. "
                f"Reliable examples: `{KDENLIVE_CLI_BIN} --json --project \"{project_vm_path}\" timeline list`, "
                f"`{KDENLIVE_CLI_BIN} --json --project \"{project_vm_path}\" timeline trim 0 0 --in 5.5 --out 16.5`, "
                f"`{KDENLIVE_CLI_BIN} --json --project \"{project_vm_path}\" filter add 0 0 fade_in_video --param duration=0.5`, "
                f"`{KDENLIVE_CLI_BIN} --json --project \"{project_vm_path}\" guide add 8.1 --label \"Main Action\"`, "
                f"and finally `{KDENLIVE_CLI_BIN} --json --project \"{project_vm_path}\" export xml -o \"{scored_result_vm_path}\"`. "
                "Do not use `project save` as the final result; when producing the requested result file, use `export xml -o` to the exact result path. "
                "CLI edits update the `.kdenlive` file on disk, but the already-open Kdenlive GUI may keep showing a stale timeline. "
                "If you need to inspect the visual result or continue with GUI-only operations after CLI edits, reload/reopen the prepared project or exported result in Kdenlive before trusting the screenshot. "
                "Verify file edits with `timeline list`, `project json`, or `ls -l` as needed."
            )
        elif is_gimp:
            seed_resource = task_pkg.get("seed_resource")
            if not isinstance(seed_resource, dict):
                seed_resource = {}
            project_vm_path = str(
                working_file_vm_path
                or seed_resource.get("prepared_cli_project_path")
                or seed_resource.get("project_vm_path")
                or task_pkg.get("prepared_cli_project_path", "")
                or ""
            )
            result_path = str(task_pkg.get("result_vm_path") or scored_result_vm_path or "")
            setup_hint = (
                "The required GIMP seed image is already open at the start of the task. "
                "Do not spend steps opening GIMP, searching for the seed, or using a file picker. "
                f"Use the prepared GIMP CLI sidecar project: `{project_vm_path}`. "
                "Do not run registry labels such as `gimp_canvas_info`, `gimp_draw_rect`, "
                "`gimp_draw_text`, or `gimp_export_render` as shell commands; they are tool names, not executables. "
                "Run only complete `cli-anything-gimp --json --project ...` commands in direct ```cli blocks. "
                f"Reliable examples: `cli-anything-gimp --json --project \"{project_vm_path}\" canvas info`, "
                f"`cli-anything-gimp --json --project \"{project_vm_path}\" draw rect --layer 0 --x1 400 --y1 700 --x2 800 --y2 820 --fill '#FF0000'`, "
                f"`cli-anything-gimp --json --project \"{project_vm_path}\" draw text --layer 0 --text \"SOLD OUT\" --x 500 --y 740 --font \"Sans Bold\" --size 48 --color '#FFFFFF'`, "
                f"and finally `cli-anything-gimp --json --project \"{project_vm_path}\" export render \"{result_path}\" --format png --overwrite`. "
                "The GIMP GUI is launched with a Script-Fu live backend on 127.0.0.1:10008. Prefer "
                "`cli-anything-gimp --json --backend live ...` commands; these commands edit the visible GIMP image directly. "
                "Sidecar `--project` commands remain available as fallback, but sidecar edits do not automatically refresh the already-open canvas. "
                "After a successful export, verify with `cli-anything-gimp --json --project "
                f"\"{project_vm_path}\" media probe \"{result_path}\"` or terminate if the requested export completed."
            )
        elif is_vlc:
            setup_hint = (
                "VLC is already open on the seed media at the start of the task. "
                "Do not spend steps searching for the seed file or launching another app. "
                "Use native VLC CLI commands for file-producing actions such as conversion or snapshot output, "
                "then use the visible VLC GUI for the requested playback, playlist, audio-effect, or menu interaction. "
                "A `cvlc` conversion writes a separate artifact on disk; inspect or open that output file in VLC instead of reloading a working document. "
                "Do not run VLC registry labels such as `vlc_open_media_file` as shell commands; run the raw command shown in the tool usage."
            )
        elif is_godot:
            project_vm_path = str(
                (task_pkg.get("seed_resource") or {}).get("launch_vm_path")
                or result_vm_path
                or ""
            )
            setup_hint = (
                "The required Godot seed project is already open at the start of the task. "
                "Do not spend steps opening Godot, searching for the project, using GUI file pickers, or opening a terminal window with pyautogui. "
                f"Current Godot project path: `{project_vm_path}`. "
                "For any persistent project change to scenes, nodes, scripts, project settings, imports, exports, or saves, use the listed `cli-anything-godot` command in a direct ```cli block first. "
                "Run only complete `cli-anything-godot ...` commands shown in the tool list; do not run registry labels such as `godot_scene_read`, `godot_scene_add_node`, or `godot_scene_set_property` as shell commands. "
                "Do not add flags or subcommands that are not shown in the tool usage: forbidden examples include `--recursive`, `--raw`, `scene save`, and `scene remove-node`. "
                "For `project set-setting`, use exactly `project set-setting \"KEY\" \"VALUE\" --section \"SECTION\"`; do not pass an extra wildcard or JSON object. "
                "Prefer commands with `--sync-gui` for edits so the visible Godot editor is refreshed after the disk change. "
                "Use the GUI only to visually confirm the synced result or for a specific operation that has no listed CLI tool. "
                "Do not type shell commands into a GUI terminal; if a shell check is needed, run it directly in a ```cli block. "
                "After each CLI edit, inspect stdout/rc; if rc is 0, continue with CLI verification or visual confirmation instead of repeating the same edit through GUI clicks."
            )
        elif is_qgis:
            project_vm_path = str(
                (task_pkg.get("seed_resource") or {}).get("launch_vm_path")
                or result_vm_path
                or ""
            )
            setup_hint = (
                "The required QGIS seed project is already open at the start of the task. "
                "Do not spend steps opening QGIS, searching for the project, using GUI file pickers, or opening a terminal window with pyautogui. "
                f"Current QGIS project path: `{project_vm_path}`. "
                "For project/layer/layout/symbology/export changes, use the listed `cli-anything-qgis` command in a direct ```cli block first. "
                "Prefer commands with `--sync-gui` for edits so the visible QGIS Desktop state is refreshed after the disk change. "
                "Use GUI actions only for visual confirmation or for a specific operation that has no listed CLI tool. "
                "Do not type shell commands into a GUI terminal; if a shell check is needed, run it directly in a ```cli block. "
                "After each CLI edit, inspect stdout/rc and save/export through CLI when the tool supports it."
            )
            if cli_steps:
                exact_commands = []
                for item in cli_steps:
                    if isinstance(item, dict) and isinstance(item.get("code"), str) and item.get("code").strip():
                        exact_commands.append(item["code"].strip())
                if exact_commands:
                    setup_hint += (
                        "\n\nExact CLI execution plan for this task:\n"
                        + "\n".join(f"{idx}. `{cmd}`" for idx, cmd in enumerate(exact_commands, 1))
                        + "\nRun these exact commands in order. Do not run exploratory commands such as process list, "
                        "process help, project info, layer list, ls, or feature list unless one of the exact commands fails. "
                        "Do not reopen/reload the project after a successful `--sync-gui` command. "
                        "After all exact commands return rc=0, terminate with success."
                    )
        elif is_musescore:
            project_vm_path = str(
                (task_pkg.get("seed_resource") or {}).get("launch_vm_path")
                or result_vm_path
                or ""
            )
            setup_hint = (
                "The required MuseScore seed score is already open at the start of the task. "
                "Do not spend steps opening MuseScore, searching for the score, using GUI file pickers, or opening a terminal window with pyautogui. "
                f"Current MuseScore project path: `{project_vm_path}`. "
                "For score edits, exports, saves, or structural inspection, use the listed `cli-anything-musescore` command in a direct ```cli block first. "
                "Prefer commands with `--sync-gui` for edits so the visible MuseScore GUI is refreshed after the disk change. "
                "Use GUI actions only for visual confirmation or for a specific operation that has no listed CLI tool."
            )
        else:
            setup_hint = (
                "The required file is already open in the application at the start of the task. "
                "Do not spend steps opening the app, searching for the file, or launching another app; "
                "begin from the already-open file."
            )
        if is_drawio:
            drawio_cli_project_path = target_drawio_vm_path or result_vm_path
            setup_hint += (
                f" Current draw.io CLI project path: `{drawio_cli_project_path}`. "
                "For CLI, do not run `drawio_shape_add` or other registry names as shell commands. "
                f"The draw.io CLI executable is `{DRAWIO_CLI_BIN}`; pass the exact project path for the file being edited. "
                "When parsing draw.io CLI JSON, shape/connect text labels are usually in the `value` field; `label` may be absent. "
                "For export commands, use `--overwrite` or remove the previous output file if the target path may already exist. "
                "For commands that need shape or connector IDs, use only IDs returned by CLI output; never invent or infer cell IDs. "
                "For multi-page diagrams, use `page list` or the `page add` JSON result to determine the 0-based page index, "
                "then pass `--page <index>` to shape/connect list, add, remove, label, move, resize, or style commands."
            )
            if export_vm_path:
                setup_hint += (
                    f" Export path for this task: `{export_vm_path}`; use it exactly for export commands."
                )
        task_guidance = f"{setup_hint} {task_guidance or ''}".strip()
    if is_gpt_agent and not disable_task_guidance:
        task_guidance = _minimal_path_context(
            task_pkg,
            working_file_vm_path=working_file_vm_path,
            prompt_cli_tools=prompt_cli_tools or getattr(agent, "cli_tools", []),
        ) or None
    if disable_task_guidance:
        # Indomain evaluation must expose only the task instruction and tools.
        task_guidance = None
        cli_steps = []
    task_id = task_pkg.get("seed_id", "unknown")
    official_qwen = QwenAgent is not None and isinstance(agent, QwenAgent)
    official_seed = SeedAgent is not None and isinstance(agent, SeedAgent)

    if official_qwen:
        agent.reset(
            logger,
            debug_message_dir=os.path.join(result_dir, "messages"),
        )
    elif official_seed:
        agent.reset(logger)
    else:
        try:
            agent.reset(logger)
        except TypeError:
            agent.reset()
    time.sleep(3)

    obs = env._get_obs()
    done = False
    step_idx = 0
    env.controller.start_recording()

    sft_steps_raw: list[dict] = []
    pending_cli_result = None

    def record_trajectory_action(
        action,
        action_timestamp: str,
        current_obs: dict,
        *,
        done_state: bool,
        execution_info: dict | None = None,
    ) -> None:
        """Persist every model action, including non-executing control actions."""
        screenshots_dir = os.path.join(result_dir, "screenshots")
        os.makedirs(screenshots_dir, exist_ok=True)
        screenshot_file = f"step_{step_idx + 1}_{action_timestamp}.png"
        with open(os.path.join(screenshots_dir, screenshot_file), "wb") as f:
            f.write(current_obs["screenshot"])

        traj_entry = {
            "step_num": step_idx + 1,
            "action_timestamp": action_timestamp,
            "action": action,
            "natural_language_action": info_dict.get("action", ""),
            "raw_action": info_dict.get("raw_action", info_dict.get("action", "")),
            "thought": info_dict.get("thought", ""),
            "done": done_state,
            "screenshot_file": screenshot_file,
        }
        if action in ("WAIT", "DONE", "FAIL"):
            traj_entry["control_action"] = True
        if isinstance(action, str) and action.startswith("__CLI__:"):
            execution_info = execution_info or {}
            traj_entry["cli_rc"] = execution_info.get("cli_returncode", -1)
            traj_entry["cli_output"] = execution_info.get("cli_output", "")
            traj_entry["cli_error"] = execution_info.get("cli_error", "")
        with open(os.path.join(result_dir, "traj.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(traj_entry, ensure_ascii=False) + "\n")

    if official_qwen and is_drawio:
        warmup_action = "__CLI__:drawio_project_info"
        action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S%f")
        try:
            obs, _, _, warmup_info = env.step(warmup_action, sleep_after_step)
            cli_out = warmup_info.get("cli_output", "")
            cli_rc = warmup_info.get("cli_returncode", -1)
            pending_cli_result = _format_cli_result(warmup_info)

            screenshots_dir = os.path.join(result_dir, "screenshots")
            os.makedirs(screenshots_dir, exist_ok=True)
            screenshot_file = f"step_0_{action_timestamp}.png"
            with open(os.path.join(screenshots_dir, screenshot_file), "wb") as f:
                f.write(obs["screenshot"])
            traj_entry = {
                "step_num": 0,
                "action_timestamp": action_timestamp,
                "action": warmup_action,
                "natural_language_action": "CLI warmup: inspect the current draw.io project metadata.",
                "thought": "",
                "done": False,
                "screenshot_file": screenshot_file,
                "forced_cli_warmup": True,
                "cli_rc": cli_rc,
                "cli_output": cli_out,
                "cli_error": warmup_info.get("cli_error", ""),
            }
            with open(os.path.join(result_dir, "traj.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(traj_entry, ensure_ascii=False) + "\n")
            logger.info("[rollout] drawio CLI warmup rc=%s", cli_rc)
        except Exception as warmup_exc:
            logger.warning("[rollout] drawio CLI warmup failed: %s", warmup_exc)

    while not done and step_idx < max_steps:
        if official_qwen:
            prompt_instruction = instruction
            if task_guidance:
                prompt_instruction += f"\n\nTask guidance:\n{task_guidance}"
            kwargs = {"cli_result": pending_cli_result} if pending_cli_result is not None else {}
            response, actions = agent.predict(prompt_instruction, obs, **kwargs)
            info_dict = {"action": agent.actions[-1] if agent.actions else "", "thought": ""}
            pending_cli_result = None
        elif official_seed:
            prompt_instruction = instruction
            if task_guidance:
                prompt_instruction += f"\n\nTask guidance:\n{task_guidance}"
            kwargs = {"cli_result": pending_cli_result} if pending_cli_result is not None else {}
            response, actions, info_dict = agent.predict(prompt_instruction, obs, **kwargs)
            pending_cli_result = None
        elif is_gpt_agent:
            prompt_instruction = instruction
            if task_guidance:
                prompt_instruction += f"\n\nEnvironment and file paths:\n{task_guidance}"
            response, actions = agent.predict(prompt_instruction, obs)
            info_dict = {
                "action": response.get("response", "") if isinstance(response, dict) else "",
                "thought": "",
            }
        else:
            response, actions, info_dict = agent.predict(
                instruction, obs, task_guidance=task_guidance, step_idx=step_idx + 1,
            )

        # SFT data
        if not official_qwen and not is_gpt_agent:
            response_content, response_reasoning = _sft_response_parts(response)
            sft_messages = _replace_images_with_paths(
                agent.last_messages_raw, result_dir, step_idx + 1
            )
            sft_messages.append({
                "role": "assistant",
                "content": response_content,
                "reasoning_content": response_reasoning,
            })
            sft_steps_raw.append({
                "id": f"{task_id}_step_{step_idx + 1}",
                "task_id": task_id,
                "step_num": step_idx + 1,
                "score": None,
                "messages": sft_messages,
            })

        if not official_qwen and not is_gpt_agent and agent.last_messages:
            with open(os.path.join(result_dir, "messages.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "task_id": task_id,
                    "instruction": instruction,
                    "task_guidance": task_guidance,
                    "messages": agent.last_messages,
                }, f, ensure_ascii=False, indent=2)

        for action in actions:
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S%f")

            if is_gpt_agent and isinstance(action, dict) and action.get("action") in ("DONE", "FAIL"):
                action = action["action"]
                done = True
                obs = env._get_obs()
                record_trajectory_action(
                    action,
                    action_timestamp,
                    obs,
                    done_state=True,
                )
                break

            if action == "WAIT":
                time.sleep(3)
                obs = env._get_obs()
                record_trajectory_action(
                    action,
                    action_timestamp,
                    obs,
                    done_state=False,
                )
                continue
            if action in ("DONE", "FAIL"):
                done = True
                obs = env._get_obs()
                record_trajectory_action(
                    action,
                    action_timestamp,
                    obs,
                    done_state=True,
                )
                break

            # CLI action — with screenshot recovery on transient VM hiccups
            try:
                if is_gpt_agent and isinstance(action, dict):
                    obs, _, _, info, _step_meta = agent.step(action)
                    raw_action = action.get("action", "")
                    if isinstance(raw_action, str):
                        action = raw_action
                elif isinstance(action, str) and action.startswith("__CLI__:"):
                    obs, _, _, info = env.step(action, sleep_after_step)
                    cli_out = info.get("cli_output", "")
                    cli_rc = info.get("cli_returncode", -1)
                    # Feed compact rc/stdout/stderr to the next model turn without hiding tail matches.
                    result_summary = _format_cli_result(info)
                    if hasattr(agent, "actions") and agent.actions and isinstance(agent.actions[-1], str):
                        agent.actions[-1] = f"{agent.actions[-1]} → [{result_summary}]"
                    if official_qwen or official_seed:
                        pending_cli_result = result_summary
                else:
                    obs, _, _, info = env.step(action, sleep_after_step)
            except RuntimeError as e:
                if "screenshot failed" in str(e):
                    logger.warning(f"[rollout] screenshot failed at step {step_idx+1}, waiting 15s and retrying...")
                    time.sleep(15)
                    try:
                        obs = env._get_obs()
                        info = {}
                        logger.info(f"[rollout] screenshot recovered at step {step_idx+1}")
                    except RuntimeError:
                        logger.error(f"[rollout] screenshot still failing at step {step_idx+1}, aborting attempt")
                        done = True
                        break
                else:
                    raise

            record_trajectory_action(
                action,
                action_timestamp,
                obs,
                done_state=done,
                execution_info=info,
            )

            if done:
                break

        step_idx += 1

    # Evaluate
    time.sleep(5)
    result_vm_path = _scored_result_path(task_pkg, str(task_pkg.get("result_vm_path", "") or ""))
    instruction = task_instruction(task_pkg)
    traj_path = os.path.join(result_dir, "traj.jsonl")

    score = 0.0
    if judge_mode != "vlm":
        raise ValueError(f"Unsupported judge_mode={judge_mode!r}; indomain rollout is VLM-only.")

    judge_usage = {}
    if judge_model and judge_api_key:
        vlm_score, vlm_reason, judge_usage = _run_vlm_judge(
            traj_path=traj_path,
            instruction=instruction,
            judge_model=judge_model,
            judge_api_key=judge_api_key,
            judge_base_url=judge_base_url,
            result_dir=result_dir,
        )
        logger.info(f"[rollout] VLM judge: {vlm_score:.2f} — {vlm_reason[:80]}")
        score = vlm_score

    _write_token_usage(agent, result_dir, task_pkg=task_pkg, score=score, judge_usage=judge_usage)

    with open(os.path.join(result_dir, "result.txt"), "w") as f:
        f.write(f"{score}\n")

    env.controller.end_recording(os.path.join(result_dir, "recording.mp4"))

    # Write SFT data
    _write_sft(sft_steps_raw, score, task_id, result_dir)

    return score, step_idx


def _write_token_usage(
    agent: SynthExecutionAgent,
    result_dir: str,
    *,
    task_pkg: dict | None = None,
    score: float | None = None,
    judge_usage: dict | None = None,
) -> None:
    """Persist API-reported token usage for one rollout episode when available."""
    usage_fn = getattr(agent, "episode_token_usage", None)
    if not callable(usage_fn):
        return
    raw = usage_fn()
    related_apps = task_pkg.get("related_apps", []) if isinstance(task_pkg, dict) else []
    usage = {
        "schema_version": 2,
        "task_id": task_pkg.get("seed_id") if isinstance(task_pkg, dict) else None,
        "domain": related_apps[0] if isinstance(related_apps, list) and related_apps else None,
        "agent": agent.__class__.__name__,
        "model": getattr(agent, "model", None),
        "score": score,
        "input_tokens": raw.get("prompt_tokens", 0),
        "output_tokens": raw.get("completion_tokens", 0),
        "total_tokens": raw.get("total_tokens", 0),
        "api_calls": raw.get("request_count", 0),
        "reported_usage_calls": raw.get("reported_usage_calls", 0),
        "missing_usage_calls": raw.get("missing_usage_calls", 0),
        "telemetry_failures": raw.get("telemetry_failures", []),
        "complete": raw.get("complete", False),
        "steps": raw.get("per_request", []),
        "judge": {
            "input_tokens": (judge_usage or {}).get("prompt_tokens", 0),
            "output_tokens": (judge_usage or {}).get("completion_tokens", 0),
            "total_tokens": (judge_usage or {}).get("total_tokens", 0),
            "raw_usage": judge_usage or {},
        },
    }
    with open(os.path.join(result_dir, "token_usage.json"), "w", encoding="utf-8") as f:
        json.dump(usage, f, ensure_ascii=False, indent=2)


def _write_sft(sft_steps_raw: list[dict], score: float, task_id: str, result_dir: str) -> None:
    """Write step-level and trajectory-level SFT JSONL."""
    if not sft_steps_raw:
        return
    for s in sft_steps_raw:
        s["score"] = score

    with open(os.path.join(result_dir, "sft_steps.jsonl"), "w", encoding="utf-8") as f:
        for s in sft_steps_raw:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    # Trajectory-level: system + alternating user/assistant
    first_msgs = sft_steps_raw[0]["messages"]
    system_msg = first_msgs[0] if first_msgs and first_msgs[0]["role"] == "system" else None
    traj_messages: list[dict] = []
    if system_msg:
        traj_messages.append(system_msg)
    for s in sft_steps_raw:
        msgs = s["messages"]
        if len(msgs) >= 2:
            traj_messages.append(msgs[-2])
            traj_messages.append(msgs[-1])

    traj_sample = {"id": task_id, "task_id": task_id, "score": score, "messages": traj_messages}
    with open(os.path.join(result_dir, "sft_trajectory.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps(traj_sample, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Docker-parallel orchestration
# ---------------------------------------------------------------------------

def run_single_task_attempt(
    task_pkg: dict,
    seed: SeedRecord,
    attempt_idx: int,
    qcow2_path: str,
    output_dir: str,
    model_name: str,
    api_key: str,
    base_url: str,
    max_steps: int,
    sleep_after_step: float,
    vm_ready_timeout: int,
    temperature: float,
    max_tokens: int,
    no_thinking: bool,
    max_image_history: int,
    official_qwen_cli: bool,
    official_qwen_cli_strict: bool,
    official_seed_cli: bool,
    official_seed_cli_strict: bool,
    console: Console,
    judge_mode: str = "vlm",
    judge_model: str = "",
    judge_api_key: str = "",
    judge_base_url: str = "",
    allow_seed_task_guidance: bool = False,
    disable_task_guidance: bool = False,
) -> float:
    """Run one task attempt in a fresh Docker container."""
    if official_seed_cli and not disable_task_guidance and not allow_seed_task_guidance:
        raise ValueError(
            "Seed CLI evaluation requires disable_task_guidance=True unless "
            "allow_seed_task_guidance=True"
        )
    task_id = task_pkg.get("seed_id", "unknown")
    # output_dir is like .../seed_id/chain_01 — extract the chain part (last component)
    chain_name = Path(output_dir).name if "chain" in str(output_dir) else ""
    prefix = re.sub(r"[^A-Za-z0-9_.-]", "-", os.environ.get("OSWORLD_ROLLOUT_CONTAINER_PREFIX", "rollout"))
    container_name = f"{prefix}{task_id}_{chain_name}_a{attempt_idx}_{datetime.datetime.now().strftime('%H%M%S')}"

    result_dir = os.path.join(output_dir, f"attempt_{attempt_idx}")
    os.makedirs(result_dir, exist_ok=True)

    container = None
    agent = None
    try:
        # 1. Start Docker container with VM readiness retry
        vm_ready = False
        for vm_attempt in range(3):
            container, server_port = _start_container_safe(qcow2_path, container_name)
            logger.info(f"[rollout] {task_id}/attempt_{attempt_idx}: container={container_name} port={server_port}")

            if _wait_vm_ready(server_port, vm_ready_timeout):
                vm_ready = True
                break

            # VM not ready — clean up and retry
            logger.warning(
                f"[rollout] VM not ready on port {server_port} after {vm_ready_timeout}s "
                f"(attempt {vm_attempt + 1}/3), retrying..."
            )
            if container is not None:
                _remove_container(container)
                container = None
            time.sleep(5)
            # Use a fresh container name for retry
            container_name = f"{prefix}{task_id}_{chain_name}_a{attempt_idx}_{datetime.datetime.now().strftime('%H%M%S')}"

        if not vm_ready:
            raise RuntimeError(f"VM not ready after 3 attempts (last port={server_port}, timeout={vm_ready_timeout}s)")

        vm = VMHandle("localhost", server_port)

        # Resolve app adapter before setup so app-specific launch quoting is used.
        related_apps = task_pkg.get("related_apps", [])
        app_name = "blender"
        if isinstance(related_apps, list) and related_apps:
            first_app = related_apps[0]
            if isinstance(first_app, str) and first_app.strip():
                app_name = first_app.strip()
        adapter = get_adapter(app_name)

        # 2. Setup: upload seed + launch app with the exact prepared file.
        if app_name.lower() == "kdenlive":
            _ensure_kdenlive_cli(vm)
        elif app_name.lower() == "godot":
            _ensure_godot_runtime(vm)
        vm_paths = prepare_seed_on_vm(vm, seed, adapter=adapter)
        if app_name.lower() == "drawio":
            _ensure_drawio_cli(vm)
        elif app_name.lower() == "zotero":
            _ensure_zotero_cli(vm)
        elif app_name.lower() == "audacity":
            _ensure_audacity_cli(vm)
        elif app_name.lower() == "gimp":
            _ensure_gimp_cli(vm)
        elif app_name.lower() == "godot":
            _ensure_godot_cli(vm)
        elif app_name.lower() == "qgis":
            _ensure_qgis_cli(vm)
        elif app_name.lower() == "kdenlive":
            _ensure_kdenlive_cli(vm)
            project_path = vm_paths.get("project_vm_path", "")
            cli_check = vm.shell(
                f"{KDENLIVE_CLI_BIN} --json --project {shlex.quote(project_path)} project info",
                wait=0.5,
            )
            if not cli_check.get("ok"):
                raise RuntimeError(
                    "Kdenlive CLI cannot read the prepared project: "
                    f"{cli_check.get('stderr', '')[-1000:]}"
                )
        elif app_name.lower() == "obs_studio":
            _ensure_obs_studio_cli(vm)
        elif app_name.lower() == "libreoffice" or app_name.lower().startswith("libreoffice_"):
            _ensure_libreoffice_cli(vm)
        elif app_name.lower() == "browser":
            _ensure_browser_cli(vm)
        launch_cmd_str = adapter.build_launch_cmd(seed, vm_paths)
        if launch_cmd_str:
            vm.shell(adapter.build_kill_cmd(), wait=1.0)
            vm.shell(launch_cmd_str, wait=0)
            time.sleep(adapter.get_app_launch_wait())
            readiness_cmd = adapter.get_readiness_command() if hasattr(adapter, "get_readiness_command") else None
            if readiness_cmd:
                ready = False
                for _retry in range(10):
                    out = vm.shell(readiness_cmd, wait=0.5)
                    if out.get("ok") and "available" in out.get("stdout", "").lower():
                        ready = True
                        break
                    time.sleep(2)
                if not ready:
                    log_excerpt = vm.shell(
                        f"tail -40 /tmp/{app_name.lower()}.log 2>/dev/null || true", wait=0
                    )
                    raise RuntimeError(
                        f"{app_name} did not become ready after launch; "
                        f"log={log_excerpt.get('stdout', '')[-1200:]}"
                    )
            # Zotero seed import is intentionally deferred to the post-launch
            # phase below. That path retries the wizard and verifies a title in
            # SQLite before the agent can act; the older one-shot wizard here
            # can report an empty library while the first-run UI is still busy.
            # Fit diagram to window so the agent can see it on first screenshot.
            if app_name.lower() == "drawio":
                vm.shell("DISPLAY=:0 xdotool key ctrl+shift+h", wait=2.0)
                time.sleep(1.0)

        # Execute post-launch commands (e.g. enable Local API, import seed file)
        if hasattr(adapter, "get_post_launch_commands"):
            post_cmds = adapter.get_post_launch_commands(seed, vm_paths)
            if post_cmds:
                # Wait for app connector to be ready
                readiness_cmd = adapter.get_readiness_command() if hasattr(adapter, "get_readiness_command") else None
                if readiness_cmd:
                    connector_ready = False
                    for _retry in range(30):
                        out = vm.shell(readiness_cmd, wait=0.5)
                        if out.get("ok") and "available" in out.get("stdout", "").lower():
                            connector_ready = True
                            break
                        time.sleep(2)
                    if not connector_ready:
                        raise RuntimeError(f"{app_name} connector did not become ready after launch")
                for cmd in post_cmds:
                    if cmd:
                        # Import commands need longer timeout (Zotero cold start)
                        old_timeout = getattr(vm, 'timeout', 30)
                        vm.timeout = max(old_timeout, 90)
                        out = {"ok": False, "stderr": "not run"}
                        for _retry in range(3):
                            out = vm.shell(cmd, wait=10.0)
                            if out.get("ok"):
                                break
                            time.sleep(3)
                        vm.timeout = old_timeout
                        if app_name.lower() == "zotero":
                            # The connector endpoint stages an import session
                            # but does not commit it on this Zotero 9 build.
                            # Use the app's import wizard, then prove that a
                            # title from the task seed is queryable before the
                            # agent sees the VM.
                            seed_title = _zotero_seed_title(seed.local_path)
                            imported = _import_zotero_seed_and_wait(
                                vm,
                                vm_paths["source_vm_path"],
                                seed_title,
                            )
                            if not imported.get("ok") or imported.get("stdout", "").strip() in ("", "[]"):
                                raise RuntimeError("Zotero seed import did not populate the task library")
                        if not out.get("ok"):
                            logger.warning(f"[rollout] post_launch cmd failed: {cmd} -> {out.get('stderr', '')[:200]}")
                        time.sleep(3)

        # 3. Agent rollout
        # Working file path for CLI tool expansion. For Blender this is the
        # prepared .blend; for draw.io it is the open .drawio project.
        blend_file = (
            vm_paths.get("prepared_blend_vm_path")
            or vm_paths.get("project_vm_path")
            or vm_paths.get("launch_vm_path")
            or task_pkg.get("result_vm_path", "")
        )
        exec_cli_tools, prompt_cli_tools = _resolve_rollout_cli_tools(app_name, adapter, task_pkg)
        cli_gui_sync_hint = adapter.get_cli_gui_sync_hint() if hasattr(adapter, 'get_cli_gui_sync_hint') else ""
        env = VMEnvAdapter(vm, blend_file=blend_file, cli_tools=exec_cli_tools)
        use_gpt_agent = _is_gpt_model(model_name)
        if official_qwen_cli:
            if QwenAgent is None:
                raise RuntimeError("QwenAgent is not available")
            agent = QwenAgent(
                model=model_name,
                api_key=api_key,
                base_url=base_url,
                max_tokens=max_tokens,
                top_p=0.9,
                temperature=temperature,
                coordinate_type="relative",
                history_n=max_image_history,
                image_max=4,
                fold_size=10,
                enable_thinking=not no_thinking,
                use_cli=True,
                tools=prompt_cli_tools,
                cli_strict=official_qwen_cli_strict,
            )
        elif official_seed_cli:
            if SeedAgent is None:
                raise RuntimeError("SeedAgent is not available")
            agent = SeedAgent(
                model=model_name,
                model_type="doubao",
                max_tokens=max_tokens,
                top_p=0.9,
                temperature=temperature,
                max_trajectory_length=None,
                history_n=max_image_history,
                max_steps=max_steps,
                use_thinking=not no_thinking,
                use_cli=True,
                tools=prompt_cli_tools,
                cli_strict=official_seed_cli_strict,
                cli_path_hint_mode="none",
                cli_gui_sync_hint=cli_gui_sync_hint,
                api_key=api_key,
                base_url=base_url,
            )
        elif use_gpt_agent:
            if GPT54Agent is None:
                raise RuntimeError("GPT54Agent is not available")
            agent = GPT54Agent(
                env=env,
                model=model_name,
                max_tokens=max_tokens,
                top_p=0.9,
                temperature=temperature,
                action_space="pyautogui",
                observation_type="screenshot",
                client_password="password",
                provider_name="docker",
                sleep_after_execution=sleep_after_step,
                reasoning_effort="xhigh",
                stateful_responses=False,
                cli_step_mode="dict",
                cli_tools=prompt_cli_tools,
                api_key=api_key,
                base_url=base_url,
            )
        else:
            agent = SynthExecutionAgent(
                model=model_name,
                api_key=api_key,
                base_url=base_url,
                max_steps=max_steps,
                max_image_history=max_image_history,
                thinking=not no_thinking,
                temperature=temperature,
                max_tokens=max_tokens,
                password="password",
                cli_tools=prompt_cli_tools,
                bpy_reference=task_pkg.get("bpy_reference", ""),
                cli_gui_sync_hint=cli_gui_sync_hint,
            )

        score, steps = run_one_attempt(
            agent,
            env,
            task_pkg,
            result_dir,
            max_steps,
            sleep_after_step,
            working_file_vm_path=blend_file,
            judge_mode=judge_mode,
            judge_model=judge_model,
            judge_api_key=judge_api_key,
            judge_base_url=judge_base_url,
            disable_task_guidance=disable_task_guidance,
            prompt_cli_tools=prompt_cli_tools,
        )
        logger.info(f"[rollout] {task_id}/attempt_{attempt_idx}: score={score:.2f}, steps={steps}")
        return score, steps

    except Exception as exc:
        tb = traceback.format_exc()
        logger.error(f"[rollout] {task_id}/attempt_{attempt_idx} ERROR: {exc}\n{tb}")
        os.makedirs(result_dir, exist_ok=True)
        if agent is not None:
            _write_token_usage(agent, result_dir, task_pkg=task_pkg, score=0.0)
        with open(os.path.join(result_dir, "result.txt"), "w") as f:
            f.write("0.0\n")
        with open(os.path.join(result_dir, "error.txt"), "w") as f:
            f.write(f"{exc}\n{tb}")
        return 0.0, -1
    finally:
        if container is not None:
            _remove_container(container)


# ---------------------------------------------------------------------------
# Task loading
# ---------------------------------------------------------------------------

def _load_tasks(task_dir: str) -> list[tuple[dict, Path]]:
    """Load task_package.json files. Returns (pkg_dict, pkg_path) pairs."""
    import glob as _glob
    tasks = []
    for p_str in sorted(_glob.glob(str(Path(task_dir) / "**" / "task_package.json"), recursive=True)):
        p = Path(p_str)
        try:
            pkg = json.loads(p.read_text(encoding="utf-8"))
            tasks.append((pkg, p))
        except Exception as e:
            logger.warning(f"Skipping {p}: {e}")
    return tasks


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Docker-parallel SFT rollout")
    parser.add_argument("--config", default="", help="YAML config file")
    parser.add_argument("--task-dir", default="")
    parser.add_argument("--setup-manifest", default="", help="Seed manifest JSON")
    parser.add_argument("--qcow2-path", default="")
    parser.add_argument("--model", default="kimi-k2-5")
    parser.add_argument("--base-url", default="https://dashscope.aliyuncs.com/compatible-mode/v1")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--n-parallel", type=int, default=2)
    parser.add_argument("--n-attempts", type=int, default=3)
    parser.add_argument("--max-steps", type=int, default=15)
    parser.add_argument("--sleep", type=float, default=2.0)
    parser.add_argument("--vm-ready-timeout", type=int, default=420)
    parser.add_argument("--no-thinking", action="store_true", default=False)
    parser.add_argument("--max-image-history", type=int, default=3)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--max-tokens", type=int, default=4096)
    parser.add_argument("--judge-mode", choices=["vlm"], default="vlm")
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE_MODEL)
    parser.add_argument("--judge-api-key", default="")
    parser.add_argument("--judge-base-url", default="")
    parser.add_argument("--skip-completed-attempts", action="store_true", default=False)
    parser.add_argument("--official-qwen-cli", action="store_true", default=False)
    parser.add_argument("--official-qwen-cli-strict", action="store_true", default=False)
    parser.add_argument("--official-seed-cli", action="store_true", default=False)
    parser.add_argument("--official-seed-cli-strict", action="store_true", default=False)
    parser.add_argument("--allow-seed-task-guidance", action="store_true", default=False)
    parser.add_argument("--disable-task-guidance", action="store_true", default=False)
    args = parser.parse_args()
    configured_api_key = ""
    configured_base_url = ""
    configured_judge_api_key = ""
    configured_judge_base_url = ""

    # Load config
    if args.config:
        import yaml
        with open(args.config, encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        task_dir = cfg.get("task_dir", "") or args.task_dir
        setup_manifest = cfg.get("setup_manifest", "") or args.setup_manifest
        qcow2_path = cfg.get("qcow2_path", "") or args.qcow2_path
        model_name = cfg.get("model_name", "") or args.model
        configured_base_url = str(cfg.get("base_url", "") or "")
        configured_api_key = str(cfg.get("api_key", "") or "")
        base_url = configured_base_url or args.base_url
        api_key = configured_api_key or args.api_key or os.environ.get("KIMI_API_KEY", "") or os.environ.get("OPENAI_API_KEY", "")
        output_dir = cfg.get("output_dir", "") or args.output_dir
        n_parallel = int(cfg.get("n_parallel", args.n_parallel))
        n_attempts = int(cfg.get("n_attempts", args.n_attempts))
        max_steps = int(cfg.get("max_steps", args.max_steps))
        sleep_after_step = float(cfg.get("sleep", args.sleep))
        vm_ready_timeout = int(cfg.get("vm_ready_timeout", args.vm_ready_timeout))
        no_thinking = cfg.get("no_thinking", args.no_thinking)
        max_image_history = int(cfg.get("max_image_history", args.max_image_history))
        temperature = float(cfg.get("temperature", args.temperature))
        max_tokens = int(cfg.get("max_tokens", args.max_tokens))
        # VLM Judge config
        judge_mode = cfg.get("judge_mode", args.judge_mode)
        judge_model = cfg.get("judge_model", "") or args.judge_model
        configured_judge_api_key = str(cfg.get("judge_api_key", "") or "")
        configured_judge_base_url = str(cfg.get("judge_base_url", "") or "")
        judge_api_key = configured_judge_api_key or args.judge_api_key or os.environ.get("KIMI_API_KEY", "") or os.environ.get("OPENAI_API_KEY", "") or api_key
        judge_base_url = configured_judge_base_url or args.judge_base_url or base_url
        skip_completed_attempts = bool(cfg.get("skip_completed_attempts", args.skip_completed_attempts))
        official_qwen_cli = bool(cfg.get("official_qwen_cli", args.official_qwen_cli))
        official_qwen_cli_strict = bool(cfg.get("official_qwen_cli_strict", args.official_qwen_cli_strict))
        official_seed_cli = bool(cfg.get("official_seed_cli", args.official_seed_cli))
        official_seed_cli_strict = bool(cfg.get("official_seed_cli_strict", args.official_seed_cli_strict))
        allow_seed_task_guidance = bool(cfg.get("allow_seed_task_guidance", args.allow_seed_task_guidance))
        disable_task_guidance = bool(cfg.get("disable_task_guidance", args.disable_task_guidance))
    else:
        task_dir = args.task_dir
        setup_manifest = args.setup_manifest
        qcow2_path = args.qcow2_path
        model_name = args.model
        base_url = args.base_url
        api_key = args.api_key or os.environ.get("KIMI_API_KEY", "") or os.environ.get("OPENAI_API_KEY", "")
        output_dir = args.output_dir
        n_parallel = args.n_parallel
        n_attempts = args.n_attempts
        max_steps = args.max_steps
        sleep_after_step = args.sleep
        vm_ready_timeout = args.vm_ready_timeout
        no_thinking = args.no_thinking
        max_image_history = args.max_image_history
        temperature = args.temperature
        max_tokens = args.max_tokens
        judge_mode = args.judge_mode
        judge_model = args.judge_model
        judge_api_key = args.judge_api_key or os.environ.get("KIMI_API_KEY", "") or os.environ.get("OPENAI_API_KEY", "") or api_key
        judge_base_url = args.judge_base_url or base_url
        skip_completed_attempts = args.skip_completed_attempts
        official_qwen_cli = args.official_qwen_cli
        official_qwen_cli_strict = args.official_qwen_cli_strict
        official_seed_cli = args.official_seed_cli
        official_seed_cli_strict = args.official_seed_cli_strict
        allow_seed_task_guidance = args.allow_seed_task_guidance
        disable_task_guidance = args.disable_task_guidance

    if not task_dir or not setup_manifest or not qcow2_path:
        raise SystemExit("--task-dir, --setup-manifest, and --qcow2-path are required")

    if official_seed_cli:
        seed_api_key = os.environ.get("DOUBAO_API_KEY", "")
        seed_base_url = os.environ.get("DOUBAO_API_URL", "")
        if not (configured_api_key or args.api_key):
            api_key = seed_api_key or api_key
        if not (configured_base_url or args.base_url != "https://dashscope.aliyuncs.com/compatible-mode/v1"):
            base_url = seed_base_url or base_url
        # Keep Seed credentials out of process arguments. Explicit judge
        # configuration still wins, while the normal Seed CLI path inherits
        # the same Ark environment as the rollout model.
        if not (configured_judge_api_key or args.judge_api_key):
            judge_api_key = seed_api_key or judge_api_key
        if not (configured_judge_base_url or args.judge_base_url):
            judge_base_url = seed_base_url or base_url or judge_base_url
    api_key = api_key or os.environ.get("KIMI_API_KEY") or os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        raise SystemExit("API key required (--api-key, config, or KIMI_API_KEY env)")

    if not output_dir:
        output_dir = str(Path(task_dir) / "_rollout_output")
    if judge_mode != "vlm":
        raise SystemExit(f"Unsupported judge_mode={judge_mode!r}; indomain rollout is VLM-only.")
    if official_qwen_cli and official_seed_cli:
        raise SystemExit("Choose one CLI agent: --official-qwen-cli or --official-seed-cli.")
    if official_seed_cli and not disable_task_guidance and not allow_seed_task_guidance:
        raise SystemExit(
            "Seed CLI evaluation requires --disable-task-guidance unless "
            "--allow-seed-task-guidance is set."
        )

    console = Console()

    # Load tasks and seeds
    tasks = _load_tasks(task_dir)
    seeds = load_seed_manifest(setup_manifest)
    seed_by_id = {s.seed_id: s for s in seeds}

    if not tasks:
        console.print(f"[yellow]No task_package.json found in {task_dir}[/yellow]")
        sys.exit(0)

    console.print(f"[bold]Loaded {len(tasks)} task(s), {n_attempts} attempts each, {n_parallel} parallel[/bold]")
    console.print(f"[dim]Model: {model_name} | Output: {output_dir}[/dim]")
    console.print(f"[dim]Judge: {judge_mode} | {judge_model}[/dim]")

    # Build work items: (task_pkg, seed, attempt_idx, task_output_dir)
    work_items = []
    skipped_completed = 0
    for pkg, pkg_path in tasks:
        seed_id = pkg.get("seed_id", "")
        seed = seed_by_id.get(seed_id)
        if not seed:
            console.print(f"[yellow]SKIP: seed {seed_id} not in manifest[/yellow]")
            continue
        chain_name = pkg_path.parent.name
        task_output = os.path.join(output_dir, seed_id, chain_name)
        for attempt_idx in range(n_attempts):
            if skip_completed_attempts:
                attempt_dir = Path(task_output) / f"attempt_{attempt_idx}"
                completion_markers = [attempt_dir / "result.txt"]
                completion_markers.insert(0, attempt_dir / "vlm_judge.json")
                if any(marker.exists() for marker in completion_markers):
                    skipped_completed += 1
                    continue
            work_items.append((pkg, seed, attempt_idx, task_output))

    console.print(f"[bold]Total work items: {len(work_items)}[/bold]")
    if skipped_completed:
        console.print(f"[dim]Skipped completed attempts: {skipped_completed}[/dim]")

    # Execute in parallel
    results: list[dict] = []
    t0 = time.time()

    with ThreadPoolExecutor(max_workers=n_parallel) as pool:
        future_map = {}
        for pkg, seed, attempt_idx, task_output in work_items:
            fut = pool.submit(
                run_single_task_attempt,
                task_pkg=pkg,
                seed=seed,
                attempt_idx=attempt_idx,
                qcow2_path=qcow2_path,
                output_dir=task_output,
                model_name=model_name,
                api_key=api_key,
                base_url=base_url,
                max_steps=max_steps,
                sleep_after_step=sleep_after_step,
                vm_ready_timeout=vm_ready_timeout,
                temperature=temperature,
                max_tokens=max_tokens,
                no_thinking=no_thinking,
                max_image_history=max_image_history,
                official_qwen_cli=official_qwen_cli,
                official_qwen_cli_strict=official_qwen_cli_strict,
                official_seed_cli=official_seed_cli,
                official_seed_cli_strict=official_seed_cli_strict,
                console=console,
                judge_mode=judge_mode,
                judge_model=judge_model,
                judge_api_key=judge_api_key,
                judge_base_url=judge_base_url,
                allow_seed_task_guidance=allow_seed_task_guidance,
                disable_task_guidance=disable_task_guidance,
            )
            future_map[fut] = (pkg.get("seed_id", "?"), attempt_idx, task_output)

        for fut in as_completed(future_map):
            seed_id, attempt_idx, task_output = future_map[fut]
            try:
                result = fut.result()
                if isinstance(result, tuple):
                    score, steps = result
                else:
                    score, steps = result, -1
            except Exception as e:
                score, steps = 0.0, -1
                logger.error(f"[rollout] {seed_id}/attempt_{attempt_idx} exception: {e}")
            results.append({
                "seed_id": seed_id,
                "attempt": attempt_idx,
                "score": score,
                "steps": steps,
                "output_dir": task_output,
            })
            color = "green" if score > 0 else "red"
            console.print(f"  [{color}]{seed_id} attempt_{attempt_idx}: score={score:.2f} steps={steps}[/{color}]")

    elapsed = time.time() - t0

    # Write per-task best_score
    from collections import defaultdict
    task_scores = defaultdict(list)
    for r in results:
        key = r["output_dir"]
        task_scores[key].append(r["score"])

    for task_output, scores in task_scores.items():
        best = max(scores)
        score_file = Path(task_output) / "best_score.txt"
        score_file.parent.mkdir(parents=True, exist_ok=True)
        score_file.write_text(f"{best:.4f}\n")

    # Summary
    all_best = [max(scores) for scores in task_scores.values()]
    n_pass = sum(1 for s in all_best if s > 0)
    all_steps = [r["steps"] for r in results if r["steps"] >= 0]
    avg_steps = sum(all_steps) / max(len(all_steps), 1)

    console.print(Panel(
        f"Tasks: {len(task_scores)}\n"
        f"Attempts/task: {n_attempts}\n"
        f"Pass (best>0): {n_pass}/{len(task_scores)}\n"
        f"Avg best: {sum(all_best) / max(len(all_best), 1):.3f}\n"
        f"Avg steps: {avg_steps:.1f}\n"
        f"Time: {elapsed:.0f}s\n"
        f"Output: {output_dir}",
        title="[bold green]Rollout Complete",
        border_style="green",
    ))

    # Merge SFT
    _merge_sft(output_dir, console)

    # Save summary
    summary_path = Path(output_dir) / "rollout_summary.json"
    summary_path.write_text(json.dumps({
        "tasks": len(task_scores),
        "n_attempts": n_attempts,
        "n_parallel": n_parallel,
        "n_pass": n_pass,
        "avg_best": sum(all_best) / max(len(all_best), 1),
        "avg_steps": avg_steps,
        "elapsed_s": elapsed,
        "results": results,
    }, ensure_ascii=False, indent=2), encoding="utf-8")


def _merge_sft(output_root: str, console: Console) -> None:
    """Merge all sft_steps.jsonl and sft_trajectory.jsonl into root."""
    steps_out = os.path.join(output_root, "sft_steps_all.jsonl")
    traj_out = os.path.join(output_root, "sft_trajectories_all.jsonl")

    n_steps = 0
    n_trajs = 0

    with open(steps_out, "w", encoding="utf-8") as fs, \
         open(traj_out, "w", encoding="utf-8") as ft:
        for p in sorted(Path(output_root).rglob("sft_steps.jsonl")):
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    fs.write(line.strip() + "\n")
                    n_steps += 1
        for p in sorted(Path(output_root).rglob("sft_trajectory.jsonl")):
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    ft.write(line.strip() + "\n")
                    n_trajs += 1

    console.print(
        f"[cyan]SFT merged: {steps_out} ({n_steps} steps), "
        f"{traj_out} ({n_trajs} trajectories)[/cyan]"
    )


if __name__ == "__main__":
    main()
