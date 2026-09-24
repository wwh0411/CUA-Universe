"""agent_base.py — VMHandle and SynthAgent base class for the synthesis loop.

Action types (unified, two kinds only):
  shell  — bash command string, dispatched via POST /execute
  gui    — pyautogui Python snippet, dispatched via POST /run_python
           coordinates must be in [0,1] relative range; scaled automatically

Both types share the same observe/act/verify interface so SetupAgent and
ValidationAgent can be implemented with minimal boilerplate.
"""
from __future__ import annotations

import base64
import re
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from loguru import logger

from task_weave.synthesis.pipeline import call_llm_message

_PYAUTOGUI_PREFIX = "import pyautogui, time; pyautogui.FAILSAFE = False; "


# ---------------------------------------------------------------------------
# VMHandle — thin HTTP wrapper around the OSWorld Flask server
# ---------------------------------------------------------------------------

class VMHandle:
    """Wraps vm_ip + server_port; provides screenshot, shell, gui."""

    def __init__(self, vm_ip: str, server_port: int = 5000, timeout: int = 30):
        self.vm_ip = vm_ip
        self.server_port = server_port
        self.timeout = timeout
        self._base = f"http://{vm_ip}:{server_port}"

    # ── screenshot ─────────────────────────────────────────────────────────

    def screenshot_bytes(self) -> bytes:
        for attempt in range(4):
            try:
                resp = httpx.get(f"{self._base}/screenshot", timeout=self.timeout, verify=False)
                if resp.status_code == 200:
                    return resp.content
                logger.warning(f"[VMHandle] screenshot HTTP {resp.status_code}, retry {attempt+1}")
                time.sleep(2)
            except Exception as e:
                logger.warning(f"[VMHandle] screenshot error: {e}, retry {attempt+1}")
                time.sleep(2)
        raise RuntimeError("screenshot failed after 4 attempts")

    def screenshot_url(self) -> str:
        return "data:image/png;base64," + base64.b64encode(self.screenshot_bytes()).decode()

    def screen_size(self) -> tuple[int, int]:
        raw = self.screenshot_bytes()
        w = struct.unpack(">I", raw[16:20])[0]
        h = struct.unpack(">I", raw[20:24])[0]
        return w, h

    # ── shell (bash) ────────────────────────────────────────────────────────

    def shell(self, command: str, wait: float = 0.5) -> dict:
        """Run a bash command via POST /execute.

        Returns {"ok": bool, "stdout": str, "stderr": str, "returncode": int}
        """
        try:
            resp = httpx.post(
                f"{self._base}/execute",
                json={"command": ["bash", "-c", command]},
                timeout=self.timeout,
                verify=False,
            )
            if resp.status_code != 200:
                return {"ok": False, "stdout": "", "stderr": resp.text[:300], "returncode": -1}
            data = resp.json()
            rc = data.get("returncode", data.get("return_code", 0))
            ok = rc == 0
            if wait > 0:
                time.sleep(wait)
            return {
                "ok": ok,
                "stdout": data.get("stdout", data.get("output", "")),
                "stderr": data.get("stderr", data.get("error", "")),
                "returncode": rc,
            }
        except Exception as e:
            return {"ok": False, "stdout": "", "stderr": str(e), "returncode": -1}

    # ── gui (pyautogui) ──────────────────────────────────────────────────────

    def gui(self, code: str, wait: float = 1.0) -> dict:
        """Run a pyautogui snippet via POST /run_python.

        Scales [0,1] relative coordinates to absolute pixels automatically.
        Returns {"ok": bool, "stdout": str, "stderr": str}
        """
        try:
            w, h = self.screen_size()
            scaled = _scale_coordinates(code, w, h)
            full_code = _PYAUTOGUI_PREFIX + scaled
            resp = httpx.post(
                f"{self._base}/run_python",
                json={"code": full_code},
                timeout=self.timeout,
                verify=False,
            )
            data = resp.json() if resp.status_code == 200 else {}
            ok = resp.status_code == 200 and data.get("status") != "error"
            if wait > 0:
                time.sleep(wait)
            return {
                "ok": ok,
                "stdout": data.get("output", ""),
                "stderr": data.get("error", ""),
            }
        except Exception as e:
            return {"ok": False, "stdout": "", "stderr": str(e)}

    # ── helpers ─────────────────────────────────────────────────────────────

    def list_dir(self, path: str) -> list[str]:
        r = self.shell(f"ls {path} 2>/dev/null || echo ''", wait=0)
        return [f for f in r["stdout"].strip().splitlines() if f]

    def file_exists(self, path: str) -> bool:
        return self.shell(f"test -e {path} && echo yes", wait=0)["stdout"].strip() == "yes"

    def window_list(self) -> str:
        return self.shell("wmctrl -l 2>/dev/null || echo ''", wait=0)["stdout"].strip()

    def download_file(self, vm_path: str, local_path: str) -> bool:
        """Download a file from the VM to a local path via base64-encoded shell output."""
        import base64
        from pathlib import Path
        try:
            result = self.shell(f"base64 -w0 {vm_path} 2>/dev/null", wait=0)
            b64 = result.get("stdout", "").strip()
            if not b64:
                logger.warning(f"[VMHandle] download_file {vm_path} → empty output (file missing?)")
                return False
            Path(local_path).parent.mkdir(parents=True, exist_ok=True)
            Path(local_path).write_bytes(base64.b64decode(b64))
            return True
        except Exception as e:
            logger.warning(f"[VMHandle] download_file error: {e}")
            return False

    def upload_file(self, local_path: str, vm_path: str) -> bool:
        """Upload a local file to the VM.

        Uses the /setup/upload endpoint.
        Returns True on success, False on failure.
        """
        try:
            from pathlib import Path
            content = Path(local_path).read_bytes()
            resp = httpx.post(
                f"{self._base}/setup/upload",
                files={"file_data": (Path(vm_path).name, content)},
                data={"file_path": vm_path},
                timeout=self.timeout,
                verify=False,
            )
            return resp.status_code == 200
        except Exception as e:
            logger.warning(f"[VMHandle] upload_file error: {e}")
            return False


# ---------------------------------------------------------------------------
# Coordinate scaling helper (mirrors capture.py _project_coordinates)
# ---------------------------------------------------------------------------

_PARAM_NAMES = {
    "click":       ["x", "y", "clicks", "interval", "button"],
    "rightClick":  ["x", "y"],
    "doubleClick": ["x", "y"],
    "moveTo":      ["x", "y"],
    "dragTo":      ["x", "y"],
}

def _scale_coordinates(code: str, screen_w: int, screen_h: int) -> str:
    import ast
    new_code = code
    for full_call in re.findall(r"(pyautogui\.\w+\([^\)]*\))", code):
        m = re.match(r"(pyautogui\.(\w+))\((.*)\)", full_call, re.DOTALL)
        if not m:
            continue
        func_expr, func_base, args_str = m.group(1), m.group(2), m.group(3)
        param_names = _PARAM_NAMES.get(func_base, [])
        try:
            parsed = ast.parse(f"f({args_str})").body[0].value
        except SyntaxError:
            continue
        args: dict = {}
        for idx, arg in enumerate(parsed.args):
            if idx < len(param_names):
                try:
                    args[param_names[idx]] = ast.literal_eval(arg)
                except Exception:
                    pass
        for kw in parsed.keywords:
            try:
                args[kw.arg] = ast.literal_eval(kw.value)
            except Exception:
                pass
        if "x" not in args or "y" not in args:
            continue
        x, y = float(args["x"]), float(args["y"])
        if x <= 1.0 and y <= 1.0:
            args["x"] = int(round(x * screen_w))
            args["y"] = int(round(y * screen_h))
        parts = [str(args[p]) for p in param_names if p in args]
        new_code = new_code.replace(full_call, f"{func_expr}({', '.join(parts)})")
    return new_code


# ---------------------------------------------------------------------------
# ActionResult
# ---------------------------------------------------------------------------

@dataclass
class ActionResult:
    ok: bool
    action_type: str         # "shell" | "gui"
    command: str             # the bash command or pyautogui code
    stdout: str = ""
    stderr: str = ""
    returncode: int = 0
    verify_ok: bool = True
    verify_stdout: str = ""
    reasoning: str = ""      # LLM's reasoning (for ValidationAgent logs)


# ---------------------------------------------------------------------------
# SynthAgent base class
# ---------------------------------------------------------------------------

class SynthAgent:
    """Base class for interactive synthesis agents.

    Subclass contract
    -----------------
    name          : str    — unique identifier, used as ctx key prefix
    max_steps     : int    — loop limit
    watch_paths   : list   — VM paths included in observe()

    build_messages(obs, ctx) -> list[dict]
        Assemble LLM chat messages from observation + context.

    parse_action(raw) -> dict
        Parse raw LLM text into action dict:
          {"type": "shell"|"gui", "command"|"code": str,
           "verify": str, "reasoning": str}

    is_done(ctx) -> bool
        Return True to exit the loop early.
    """

    name: str = "base"
    max_steps: int = 10
    watch_paths: list[str] = field(default_factory=lambda: ["/home/user", "/home/user/Desktop"])

    def __init__(self, model_name: str, base_url: str, api_key: str, **kwargs):
        self.model_name = model_name
        self.base_url = base_url
        self.api_key = api_key
        for k, v in kwargs.items():
            setattr(self, k, v)

    # ── subclass hooks ──────────────────────────────────────────────────────

    def build_messages(self, obs: dict, ctx: dict) -> list[dict]:
        raise NotImplementedError

    def parse_action(self, raw: str) -> dict:
        """Default: extract ## Type, ## Code/Command, ## Verify blocks."""
        # type
        type_m = re.search(r"##\s*Type\s*:?\s*(shell|gui)", raw, re.IGNORECASE)
        atype = type_m.group(1).lower() if type_m else "shell"

        # code block
        code_blocks = re.findall(r"```(?:bash|python|sh)?\s*(.*?)\s*```", raw, re.DOTALL)
        code = code_blocks[0].strip() if code_blocks else ""

        # verify block (second code block or explicit ## Verify section)
        verify = ""
        if len(code_blocks) >= 2:
            verify = code_blocks[1].strip()
        else:
            vm = re.search(r"##\s*Verify\s*:?\s*\n```(?:\w+)?\s*(.*?)\s*```", raw, re.DOTALL)
            if vm:
                verify = vm.group(1).strip()

        # reasoning
        rm = re.search(r"##\s*Reasoning\s*:?\s*\n(.*?)(?=##|\Z)", raw, re.DOTALL)
        reasoning = rm.group(1).strip() if rm else ""

        return {"type": atype, "code": code, "verify": verify, "reasoning": reasoning}

    def is_done(self, ctx: dict) -> bool:
        return ctx.get(f"{self.name}_done", False)

    # ── common observe / act ────────────────────────────────────────────────

    def observe(self, vm: VMHandle, ctx: dict) -> dict:
        try:
            screenshot_url = vm.screenshot_url()
            ctx["_last_screenshot_url"] = screenshot_url
        except Exception as e:
            logger.warning(f"[{self.name}] screenshot failed: {e}, reusing last")
            screenshot_url = ctx.get("_last_screenshot_url", "data:image/png;base64,")
        obs: dict[str, Any] = {
            "screenshot_url": screenshot_url,
            "windows": vm.window_list(),
            "files": {p: vm.list_dir(p) for p in self.watch_paths},
        }
        return obs

    def act(self, vm: VMHandle, action: dict) -> ActionResult:
        atype = action.get("type", "shell")
        code  = action.get("code", action.get("command", ""))
        verify = action.get("verify", "")
        reasoning = action.get("reasoning", "")

        # ── execute main action ─────────────────────────────────────────
        if atype == "shell":
            r = vm.shell(code)
            result = ActionResult(
                ok=r["ok"], action_type="shell", command=code,
                stdout=r["stdout"], stderr=r["stderr"],
                returncode=r["returncode"], reasoning=reasoning,
            )
        elif atype == "gui":
            r = vm.gui(code)
            result = ActionResult(
                ok=r["ok"], action_type="gui", command=code,
                stdout=r["stdout"], stderr=r["stderr"],
                returncode=0 if r["ok"] else 1, reasoning=reasoning,
            )
        else:
            result = ActionResult(
                ok=False, action_type=atype, command=code,
                stderr=f"unknown action type: {atype}", reasoning=reasoning,
            )

        # ── run optional verify ──────────────────────────────────────────
        if verify:
            vr = vm.shell(verify, wait=0.3)
            result.verify_ok = vr["ok"]
            result.verify_stdout = vr["stdout"]

        return result

    # ── agent loop ──────────────────────────────────────────────────────────

    def run_loop(self, vm: VMHandle, ctx: dict) -> dict:
        log_key = f"{self.name}_log"
        ctx.setdefault(log_key, [])

        # Optional: directory to save per-step screenshots as PNG files
        shot_dir: Path | None = None
        if ctx.get("_screenshot_dir"):
            shot_dir = Path(ctx["_screenshot_dir"]) / self.name
            shot_dir.mkdir(parents=True, exist_ok=True)

        for step in range(self.max_steps):
            logger.info(f"[{self.name}] step {step + 1}/{self.max_steps}")

            obs = self.observe(vm, ctx)

            # Save screenshot to file if a directory is configured
            screenshot_path: str = ""
            if shot_dir:
                png_path = shot_dir / f"step_{step + 1:02d}.png"
                try:
                    raw_png = base64.b64decode(
                        obs["screenshot_url"].split(",", 1)[-1]
                    )
                    png_path.write_bytes(raw_png)
                    screenshot_path = str(png_path)
                except Exception as e:
                    logger.warning(f"[{self.name}] failed to save screenshot: {e}")

            messages = self.build_messages(obs, ctx)

            raw = call_llm_message(
                self.model_name, self.base_url, self.api_key,
                messages, max_tokens=1024, temperature=0.5,
            ).get("content", "")

            if not raw:
                logger.warning(f"[{self.name}] empty LLM response, skipping step")
                continue

            action = self.parse_action(raw)
            result = self.act(vm, action)

            entry: dict = {
                "step": step + 1,
                "reasoning": result.reasoning,
                "type": result.action_type,
                "command": result.command,
                "stdout": result.stdout[:400],
                "stderr": result.stderr[:200],
                "returncode": result.returncode,
                "verify_ok": result.verify_ok,
                "verify_stdout": result.verify_stdout[:200],
            }
            if screenshot_path:
                entry["screenshot"] = screenshot_path
            ctx[log_key].append(entry)

            logger.info(
                f"[{self.name}] step {step + 1} "
                f"ok={result.ok} verify_ok={result.verify_ok} rc={result.returncode}"
            )

            if self.is_done(ctx):
                logger.info(f"[{self.name}] done at step {step + 1}")
                break

        return ctx
