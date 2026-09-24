"""Screenshot capture utilities for the OS-Gym synthesis pipeline.

Two capture modes
-----------------
1. explore=True (default, recommended)
   After each screenshot, an LLM looks at the current state and decides what
   GUI action to perform next in order to expose a *different* app state.
   This works for any desktop application — no hardcoded coordinates or shortcuts.

2. explore=False
   Screenshots are taken at 2-second intervals with no interaction.
   All screenshots will be identical if the app is idle.  Only useful when
   loading from a live VM that is already being driven externally.

Screenshots are saved to ``save_dir`` as PNG files when provided.
"""

from __future__ import annotations

import ast
import base64
import json
import os
import re
import struct
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx
from loguru import logger

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

# ---------------------------------------------------------------------------
# Exploration prompt — software-agnostic
# ---------------------------------------------------------------------------

_EXPLORE_SYSTEM = """\
You are a GUI exploration agent. Your goal is to reveal as many different \
UI states of the application as possible across a sequence of screenshots.

Each time you are given a screenshot, decide ONE pyautogui action that will \
change the visible UI state — for example: open a menu, click a button, \
right-click to show a context menu, use a keyboard shortcut, etc.

Rules:
- Prefer actions that reveal new panels, dialogs, menus, or toolbars.
- Avoid actions that might close the application or navigate away from it.
- Avoid repeating an action you have already tried (your previous actions are shown in the conversation above).

Respond in this exact format:
## Action:
[one-sentence description of what you will do and why it reveals new UI state]
## Code:
```python
pyautogui.xxx(x, y)
```
Use relative coordinates in [0, 1] range where (0,0) is top-left and (1,1) is
bottom-right (e.g. pyautogui.click(0.5, 0.05) for the center of the menu bar).
"""

_EXPLORE_USER = """\
App: {app_description}

Current screenshot is attached. What is the single best next action to \
reveal a new/different UI state?
"""

# History templates — mirrors kimi_agent's THOUGHT_HISTORY_TEMPLATE_*
_HISTORY_TEMPLATE_THINKING = "◁think▷{thought}◁/think▷## Action:\n{action}\n"
_HISTORY_TEMPLATE_NON_THINKING = "## Action:\n{action}\n"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _bytes_to_data_url(image_bytes: bytes) -> str:
    return f"data:image/png;base64,{base64.b64encode(image_bytes).decode()}"


def _png_screen_size(png_bytes: bytes) -> tuple[int, int]:
    """Read width/height from PNG header bytes (no PIL needed)."""
    w = struct.unpack(">I", png_bytes[16:20])[0]
    h = struct.unpack(">I", png_bytes[20:24])[0]
    return w, h


def _project_coordinates(code: str, screen_width: int, screen_height: int) -> str:
    """Scale [0,1] relative coordinates in pyautogui calls to absolute pixels.

    Copied from kimi_agent.project_coordinate_to_absolute_scale — handles
    click/rightClick/doubleClick/moveTo/dragTo with positional or keyword args.
    """
    def _proj(x, y):
        if x <= 1.0 and y <= 1.0:
            return int(round(x * screen_width)), int(round(y * screen_height))
        return int(round(x)), int(round(y))

    _PARAM_NAMES = {
        "click":       ["x", "y", "clicks", "interval", "button", "duration", "pause"],
        "rightClick":  ["x", "y", "duration", "tween", "pause"],
        "middleClick": ["x", "y", "duration", "tween", "pause"],
        "doubleClick": ["x", "y", "interval", "button", "duration", "pause"],
        "tripleClick": ["x", "y", "interval", "button", "duration", "pause"],
        "moveTo":      ["x", "y", "duration", "tween", "pause"],
        "dragTo":      ["x", "y", "duration", "button", "mouseDownUp", "pause"],
    }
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
                    continue
        for kw in parsed.keywords:
            try:
                args[kw.arg] = ast.literal_eval(kw.value)
            except Exception:
                continue
        if "x" not in args or "y" not in args:
            continue
        try:
            args["x"], args["y"] = _proj(float(args["x"]), float(args["y"]))
        except (TypeError, ValueError):
            continue
        parts = [str(args[p]) for p in param_names if p in args]
        for kw in parsed.keywords:
            if kw.arg not in set(param_names[:len(parts)]):
                parts.append(f"{kw.arg}={args.get(kw.arg, kw.arg)}")
        new_code = new_code.replace(full_call, f"{func_expr}({', '.join(parts)})")
    return new_code



def _save_screenshot(image_bytes: bytes, save_dir: Path | None, idx: int) -> str | None:
    if save_dir is None:
        return None
    save_dir.mkdir(parents=True, exist_ok=True)
    path = save_dir / f"screenshot_{idx:03d}.png"
    path.write_bytes(image_bytes)
    logger.info(f"[capture] saved → {path}")
    return str(path)


def _get_screenshot_bytes(vm_ip: str, server_port: int) -> bytes:
    last_exc: Exception | None = None
    for attempt in range(4):
        try:
            resp = httpx.get(
                f"http://{vm_ip}:{server_port}/screenshot",
                timeout=45,
                verify=False,
            )
            resp.raise_for_status()
            return resp.content
        except Exception as exc:
            last_exc = exc
            logger.warning(
                f"[capture] screenshot fetch failed from {vm_ip}:{server_port} "
                f"(attempt {attempt + 1}/4): {exc}"
            )
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"screenshot failed after 4 attempts: {last_exc}")


_PYAUTOGUI_PREFIX = (
    "import pyautogui, time; pyautogui.FAILSAFE = False; "
)

def _execute_command(vm_ip: str, server_port: int, command: str, wait: float = 5.0) -> bool:
    """Execute a shell command on the VM via the /execute endpoint.

    Args:
        command: Shell command string, e.g. "DISPLAY=:0 drawio > /tmp/app.log 2>&1 &"
        wait: Seconds to wait after execution (allow app to start up).

    Returns True on success, False on failure.
    """
    try:
        resp = httpx.post(
            f"http://{vm_ip}:{server_port}/execute",
            json={"command": ["bash", "-c", command]},
            timeout=15,
            verify=False,
        )
        if resp.status_code != 200:
            logger.warning(f"[capture] execute FAILED: status={resp.status_code} body={resp.text[:200]}")
            return False
        logger.info(f"[capture] execute OK: {command!r}, waiting {wait}s for app to start")
        time.sleep(wait)
        return True
    except Exception as e:
        logger.warning(f"[capture] execute error: {e}")
        return False


def _run_pyautogui(vm_ip: str, server_port: int, code: str) -> bool:
    """Execute a pyautogui snippet on the VM via the /run_python endpoint.

    Prepends the necessary imports so the server-side script runs correctly.
    Returns True on success, False on failure.
    """
    full_code = _PYAUTOGUI_PREFIX + code
    try:
        resp = httpx.post(
            f"http://{vm_ip}:{server_port}/run_python",
            json={"code": full_code},
            timeout=15,
            verify=False,
        )
        result = resp.json() if resp.status_code == 200 else {}
        if resp.status_code != 200 or result.get("status") == "error":
            logger.warning(f"[capture] pyautogui FAILED: status={resp.status_code} "
                           f"error={result.get('error', resp.text[:200])}")
            return False
        logger.info(f"[capture] pyautogui OK: {code[:80]}")
        return True
    except Exception as e:
        logger.warning(f"[capture] pyautogui error: {e}")
        return False


def _ask_llm_for_action(
    screenshot_data_url: str,
    app_description: str,
    history: list[dict],
    model_name: str,
    base_url: str,
    api_key: str,
    max_image_history: int = 3,
    focus_hint: str | None = None,
    screen_size: tuple[int, int] = (1920, 1080),
    enable_thinking: bool = True,
) -> tuple[str, str, str] | tuple[None, None, None]:
    """Ask the LLM what pyautogui action to perform next.

    Args:
        history: list of dicts with keys ``thought``, ``action``, ``screenshot_url``.
        max_image_history: how many recent screenshots to include as images in the conversation.

    Returns:
        (thought, action_text, code) or (None, None, None) on failure.
    """
    from task_weave.synthesis.pipeline import call_llm_message

    # Build multi-turn messages — mirrors kimi_agent's predict()
    system_content = _EXPLORE_SYSTEM
    if focus_hint:
        system_content += f"\nYour exploration focus for this session: {focus_hint}"
    messages: list[dict] = [{"role": "system", "content": system_content}]

    # Interleave history — mirrors kimi_agent's predict():
    # old steps (beyond max_image_history) → merged into ONE assistant message (no image)
    # recent steps → user: [image] + assistant: [thought+action]
    old_texts: list[str] = []
    old_flushed = False
    for i, h in enumerate(history):
        template = _HISTORY_TEMPLATE_THINKING if h.get("thought") else _HISTORY_TEMPLATE_NON_THINKING
        assistant_text = template.format(thought=h.get("thought", ""), action=h.get("action", ""))

        use_image = i >= len(history) - max_image_history
        if use_image:
            if old_texts and not old_flushed:
                messages.append({"role": "assistant", "content": "\n".join(old_texts)})
                old_flushed = True
            messages.append({
                "role": "user",
                "content": [{"type": "image_url", "image_url": {"url": h["screenshot_url"]}}],
            })
            messages.append({"role": "assistant", "content": assistant_text})
        else:
            old_texts.append(assistant_text)

    # Edge case: all history is old (len(history) <= max_image_history never triggers, but
    # if max_image_history=0 or history is very short, flush any remaining old texts)
    if old_texts and not old_flushed:
        messages.append({"role": "assistant", "content": "\n".join(old_texts)})

    # Current screenshot — bundle app description + question with the image (avoids consecutive user messages)
    messages.append({
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": screenshot_data_url}},
            {"type": "text", "text": _EXPLORE_USER.format(app_description=app_description)},
        ],
    })

    # Log the full prompt (strip base64 to keep logs readable — mirrors kimi_agent's _sanitize)
    def _sanitize(msgs: list[dict]) -> list[dict]:
        result = []
        for m in msgs:
            if isinstance(m.get("content"), list):
                new_content = []
                for item in m["content"]:
                    if item.get("type") == "image_url":
                        new_content.append({"type": "image_url", "image_url": {"url": "[base64_image_omitted]"}})
                    else:
                        new_content.append(item)
                result.append({"role": m["role"], "content": new_content})
            else:
                result.append(m)
        return result

    logger.info(f"[capture] exploration prompt:\n{json.dumps(_sanitize(messages), indent=2, ensure_ascii=False)}")

    msg = call_llm_message(
        model_name, base_url, api_key, messages,
        max_tokens=512, temperature=0.7,
        enable_thinking=enable_thinking,
    )
    if not msg or not msg.get("content"):
        return None, None, None

    logger.info(f"[capture] exploration response:\n{json.dumps(msg, indent=2, ensure_ascii=False)}")

    # Extract thought from reasoning_content (thinking mode) — mirrors kimi_agent
    thought = msg.get("reasoning_content", "").strip()

    content = msg["content"].lstrip()

    # Non-thinking fallback: extract ## Thought section from content (kimi_agent non-thinking pattern)
    if not thought:
        thought_match = re.search(
            r'^##\s*Thought\s*:?[\n\r]+(.*?)(?=^##\s*Action:|^##|\Z)',
            content, re.DOTALL | re.MULTILINE,
        )
        if thought_match:
            thought = thought_match.group(1).strip()

    # Trim to ## Action section (kimi_agent pattern)
    m_action_start = re.search(r"^##\s*Action\b", content, flags=re.MULTILINE)
    if m_action_start:
        content = content[m_action_start.start():]

    # Extract ## Action text
    action_match = re.search(
        r"^\s*##\s*Action\s*:?\s*[\n\r]+(.*?)(?=^\s*##|\Z)",
        content, re.DOTALL | re.MULTILINE,
    )
    action_text = action_match.group(1).strip() if action_match else ""

    # Extract python code block (kimi_agent pattern)
    code_blocks = re.findall(r"```(?:python)?\s*(.*?)\s*```", content, re.DOTALL | re.IGNORECASE)
    if not code_blocks:
        logger.warning(f"[capture] LLM returned no code block: {msg['content'][:200]}")
        return thought, action_text, None

    code = code_blocks[-1].strip()
    # Scale [0,1] relative coordinates to absolute pixels — mirrors kimi_agent
    code = _project_coordinates(code, screen_size[0], screen_size[1])
    logger.info(f"[capture] thought={thought[:80]!r} action={action_text!r} code={code!r}")
    return thought, action_text, code


# ---------------------------------------------------------------------------
# Main capture functions
# ---------------------------------------------------------------------------

def capture_from_vm(
    vm_ip: str,
    server_port: int = 5000,
    n: int = 12,
    save_dir: str | None = None,
    explore: bool = True,
    app_description: str = "a desktop application",
    model_name: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    focus_hint: str | None = None,
    app_launch_cmd: str | None = None,
    app_launch_wait: float = 8.0,
    post_launch_cmds: list[str] | None = None,
    enable_thinking: bool = False,
) -> tuple[list[str], list[dict]]:
    """Capture ``n`` screenshots from a running OSWorld VM.

    When ``explore=True``, after each screenshot the LLM looks at the current
    state and decides what GUI action to perform next, ensuring every screenshot
    shows a meaningfully different UI state. Works for any application.

    When ``explore=False``, screenshots are taken 2 s apart with no interaction.

    Args:
        vm_ip: IP address of the OSWorld VM.
        server_port: Port of the OSWorld HTTP server (default 5000).
        n: Number of screenshots to capture.
        save_dir: Directory to save PNG files (created if needed). None = no save.
        explore: Whether to use LLM-driven exploration between captures.
        app_description: Short description of the app (used in the explore prompt).
        model_name: LLM model for exploration (required when explore=True).
        base_url: API base URL (falls back to OPENAI_BASE_URL env var).
        api_key: API key (falls back to OPENAI_API_KEY / KIMI_API_KEY env var).
        focus_hint: Optional exploration focus appended to the system prompt.
        app_launch_cmd: Shell command to launch the target app before exploration,
            e.g. "DISPLAY=:0 drawio > /tmp/drawio.log 2>&1 &".
        app_launch_wait: Seconds to wait after launching the app (default 8).
        post_launch_cmds: Optional shell commands to run after app launch and wait,
            for app-specific setup that must happen before screenshot 1.

    Returns:
        Tuple of (image_data_urls, action_history):
        - image_data_urls: List of base64 data: URL strings (image/png).
        - action_history: List of dicts {thought, action, screenshot_index, screenshot_path}
          from the exploration agent. Empty when explore=False or no actions were taken.
    """
    if explore and not model_name:
        raise ValueError("model_name is required when explore=True")

    # Launch the app and wait until the screenshot actually changes (app loaded)
    if app_launch_cmd:
        logger.info(f"[capture] launching app: {app_launch_cmd!r}")
        baseline = _get_screenshot_bytes(vm_ip, server_port)
        _execute_command(vm_ip, server_port, app_launch_cmd, wait=0)
        deadline = time.time() + app_launch_wait
        changed = False
        while time.time() < deadline:
            time.sleep(2.0)
            current = _get_screenshot_bytes(vm_ip, server_port)
            if current != baseline and not changed:
                changed = True
                logger.info("[capture] app launched — screenshot changed, waiting until deadline...")
        if changed:
            logger.info(f"[capture] app ready after {app_launch_wait}s total wait")
        else:
            logger.warning(f"[capture] app screenshot unchanged after {app_launch_wait}s, proceeding anyway")
        for cmd in post_launch_cmds or []:
            if cmd:
                logger.info(f"[capture] running post-launch command: {cmd!r}")
                _execute_command(vm_ip, server_port, cmd, wait=2.0)

    # Get screen size from first screenshot (used for coordinate scaling)
    first_bytes = _get_screenshot_bytes(vm_ip, server_port)
    screen_size = _png_screen_size(first_bytes)
    logger.info(f"[capture] screen size: {screen_size[0]}x{screen_size[1]}")

    _save_dir = Path(save_dir) if save_dir else None
    urls: list[str] = []
    action_history: list[dict] = []  # lightweight persisted history
    llm_history: list[dict] = []     # in-memory history with screenshot_url for next-step prompting

    for i in range(n):
        logger.info(f"[capture] screenshot {i + 1}/{n}")

        img_bytes = _get_screenshot_bytes(vm_ip, server_port)
        screenshot_path = _save_screenshot(img_bytes, _save_dir, i + 1)
        data_url = _bytes_to_data_url(img_bytes)
        urls.append(data_url)

        # After the last screenshot we don't need to explore any further
        if not explore or i == n - 1:
            if not explore:
                time.sleep(2.0)
            continue

        # Ask LLM what to do next
        thought, action_text, code = _ask_llm_for_action(
            screenshot_data_url=data_url,
            app_description=app_description,
            history=llm_history,
            model_name=model_name,
            base_url=base_url,
            api_key=api_key,
            focus_hint=focus_hint,
            screen_size=screen_size,
            enable_thinking=enable_thinking,
        )

        if code:
            logger.info(f"[capture] exploration action [{i}]: {code}")
            ok = _run_pyautogui(vm_ip, server_port, code)
            if ok:
                llm_history.append({
                    "thought": thought or "",
                    "action": action_text or code,
                    "screenshot_url": data_url,
                })
                action_history.append({
                    "thought": thought or "",
                    "action": action_text or code,
                    "screenshot_index": i + 1,
                    "screenshot_path": screenshot_path or "",
                })
            time.sleep(2.0)   # let the UI fully settle before next screenshot
        else:
            logger.warning("[capture] no action from LLM, waiting 2s")
            time.sleep(2.0)

    logger.info(f"[capture] done — {len(urls)} screenshot(s)")
    if _save_dir:
        logger.info(f"[capture] screenshots saved to {_save_dir}")
    return urls, action_history


def capture_from_env(
    env,
    n: int = 12,
    save_dir: str | None = None,
) -> list[str]:
    """Capture screenshots via a DesktopEnv instance (no exploration actions).

    For LLM-driven exploration use ``capture_from_vm`` with the env's vm_ip.
    """
    _save_dir = Path(save_dir) if save_dir else None
    urls: list[str] = []

    for i in range(n):
        logger.info(f"[capture] screenshot {i + 1}/{n} from env")
        img_bytes = env.controller.get_screenshot()
        _save_screenshot(img_bytes, _save_dir, i + 1)
        urls.append(_bytes_to_data_url(img_bytes))
        if i < n - 1:
            time.sleep(2.0)

    logger.info(f"[capture] done — {len(urls)} screenshot(s) from env")
    return urls


# ---------------------------------------------------------------------------
# Load from local directory
# ---------------------------------------------------------------------------

def _natural_sort_key(path: Path) -> list:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", path.name)]


def load_from_dir(image_dir: str, num_images: int = 100) -> list[str]:
    """Load up to ``num_images`` images from a local directory as data URLs."""
    dir_path = Path(image_dir)
    if not dir_path.is_dir():
        raise FileNotFoundError(f"Image directory not found: {image_dir}")

    paths = sorted(
        (p for p in dir_path.iterdir() if p.suffix.lower() in IMAGE_EXTENSIONS),
        key=_natural_sort_key,
    )
    if not paths:
        raise RuntimeError(f"No image files found in {image_dir}")

    selected = paths[:num_images]
    logger.info(f"[capture] found {len(paths)} image(s) in {image_dir}, using {len(selected)}")

    return [_bytes_to_data_url(p.read_bytes()) for p in selected]


# ---------------------------------------------------------------------------
# Parallel Docker capture
# ---------------------------------------------------------------------------

_DOCKER_IMAGE = "happysixd/osworld-docker:latest"
_CONTAINER_PREFIX = "osworld_capture"


def _get_used_ports() -> set[int]:
    """Get all currently used ports (system + Docker containers)."""
    import psutil
    import docker

    # System ports
    used = set(conn.laddr.port for conn in psutil.net_connections())

    # Docker container ports
    try:
        client = docker.from_env()
        for container in client.containers.list():
            ports = container.attrs.get("NetworkSettings", {}).get("Ports", {})
            if ports:
                for port_mappings in ports.values():
                    if port_mappings:
                        used.update(int(p["HostPort"]) for p in port_mappings)
    except Exception as e:
        logger.warning(f"[capture] failed to query Docker ports: {e}")

    return used


def _allocate_ports(base_port: int, count: int) -> list[int]:
    """Allocate ``count`` consecutive available ports starting from ``base_port``."""
    used = _get_used_ports()
    allocated = []
    port = base_port
    while len(allocated) < count and port < 65535:
        if port not in used:
            allocated.append(port)
            used.add(port)  # reserve for next iteration
        port += 1
    if len(allocated) < count:
        raise RuntimeError(f"Could not allocate {count} ports starting from {base_port}")
    return allocated


def _start_container(qcow2_path: str, name: str, server_port: int, vnc_port: int,
                     cdp_port: int | None = None, web_port: int | None = None):
    import docker  # lazy import — only needed for this path

    # Docker treats relative bind sources as named volumes. Resolve here because
    # both managed and parallel callers may receive a config-relative image path.
    qcow2_path = os.path.abspath(os.path.expanduser(qcow2_path))
    client = docker.from_env()
    try:
        old = client.containers.get(name)
        old.remove(force=True)
        logger.info(f"[capture] removed existing container '{name}'")
    except Exception:
        pass

    ports: dict = {"5000/tcp": server_port, "8006/tcp": vnc_port}
    if cdp_port is not None:
        ports["9222/tcp"] = cdp_port
    if web_port is not None:
        ports["8080/tcp"] = web_port

    volumes = {qcow2_path: {"bind": "/System.qcow2", "mode": "ro"}}
    backing_path = _qcow2_backing_file(qcow2_path)
    if backing_path and os.path.exists(backing_path):
        volumes[backing_path] = {"bind": backing_path, "mode": "ro"}

    container = client.containers.run(
        _DOCKER_IMAGE,
        detach=True,
        name=name,
        cap_add=["NET_ADMIN"],
        devices=["/dev/kvm:/dev/kvm"],
        ports=ports,
        # Mount as /System.qcow2:ro — install.sh hardcodes this path in:
        #   qemu-img create -f qcow2 -b /System.qcow2 -F qcow2 /boot.qcow2
        # The container creates a writable overlay at /boot.qcow2, so multiple
        # parallel containers can safely share the same read-only qcow2 image.
        volumes=volumes,
    )
    logger.info(f"[capture] started '{name}' server_port={server_port}")
    return container


def _qcow2_backing_file(qcow2_path: str) -> str | None:
    """Return the absolute backing file for a qcow2 image when qemu-img reports one."""
    try:
        result = subprocess.run(
            ["qemu-img", "info", "--output=json", qcow2_path],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except Exception as exc:
        logger.warning(f"[capture] failed to inspect qcow2 backing file for {qcow2_path}: {exc}")
        return None
    if result.returncode != 0:
        logger.warning(f"[capture] qemu-img info failed for {qcow2_path}: {result.stderr.strip()[:300]}")
        return None
    try:
        info = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    backing = info.get("full-backing-filename") or info.get("backing-filename")
    return str(backing) if backing else None


def _wait_vm_ready(server_port: int, timeout: int = 300) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            resp = httpx.get(f"http://localhost:{server_port}/screenshot", timeout=5)
            if resp.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(3)
    return False


def _remove_container(container) -> None:
    try:
        container.stop(timeout=10)
        container.remove()
        logger.info(f"[capture] removed container '{container.name}'")
    except Exception as e:
        logger.warning(f"[capture] failed to remove container '{container.name}': {e}")


_DEFAULT_ROLES = [
    "Focus on the menu bar — open every top-level menu and explore its sub-menus.",
    "Focus on right-click context menus — right-click on different UI elements (canvas, items, toolbars).",
    "Focus on keyboard shortcuts and dialog boxes — use common shortcuts (Ctrl+Z, Ctrl+S, F2, Escape, etc.) to trigger dialogs.",
    "Focus on settings, preferences, and configuration panels — open any settings or properties dialogs.",
]


def capture_parallel_docker(
    qcow2_path: str,
    num_containers: int,
    app_description: str,
    model_name: str,
    base_url: str | None = None,
    api_key: str | None = None,
    n_per_container: int = 12,
    base_server_port: int = 5000,
    base_vnc_port: int = 8006,
    save_dir: str | None = None,
    roles: list[str] | None = None,
    app_launch_cmd: str | None = None,
    app_launch_wait: float = 8.0,
    enable_thinking: bool = False,
) -> tuple[list[str], list[dict]]:
    """Start ``num_containers`` Docker containers sharing the same read-only qcow2,
    capture screenshots in parallel, merge results, then tear down all containers.

    Args:
        qcow2_path:       Absolute path to Ubuntu.qcow2 (mounted :ro).
        num_containers:   How many containers to run in parallel.
        app_description:  Passed to LLM exploration prompt.
        model_name:       LLM model for exploration.
        base_url:         API base URL.
        api_key:          API key.
        n_per_container:  Screenshots per container.
        base_server_port: First candidate host port for VM port 5000; skips conflicts.
        base_vnc_port:    First candidate host port for VM port 8006; skips conflicts.
        save_dir:         Root dir for screenshots; each container gets a sub-dir.
        roles:            Per-container exploration focus hints. Cycles if fewer than
                          num_containers. Defaults to _DEFAULT_ROLES when None.
        app_launch_cmd:   Shell command to launch the target app before exploration,
                          e.g. "DISPLAY=:0 drawio > /tmp/drawio.log 2>&1 &".
        app_launch_wait:  Seconds to wait after launching the app (default 8).

    Returns:
        Tuple of (all_urls, all_history) merged from all containers:
        - all_urls: Merged list of base64 data URLs from all containers.
        - all_history: Merged list of action_history dicts from all containers.
    """
    _roles = roles if roles is not None else _DEFAULT_ROLES
    assigned_roles = [_roles[i % len(_roles)] for i in range(num_containers)]

    if save_dir is None:
        from datetime import datetime
        save_dir = f"synthesis_capture_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        logger.info(f"[capture] save_dir not set, defaulting to: {save_dir}")

    server_ports = _allocate_ports(base_server_port, num_containers)
    vnc_ports = _allocate_ports(base_vnc_port, num_containers)
    cdp_ports = _allocate_ports(9222, num_containers)
    web_ports = _allocate_ports(8080, num_containers)
    containers: list = []

    try:
        # --- start all containers in parallel ---
        logger.info(f"[capture] starting {num_containers} container(s)...")
        with ThreadPoolExecutor(max_workers=num_containers) as pool:
            start_futures = {
                pool.submit(
                    _start_container,
                    qcow2_path,
                    f"{_CONTAINER_PREFIX}_{i}",
                    server_ports[i],
                    vnc_ports[i],
                    cdp_ports[i],
                    web_ports[i],
                ): i
                for i in range(num_containers)
            }
            containers = [None] * num_containers
            for fut in as_completed(start_futures):
                i = start_futures[fut]
                containers[i] = fut.result()

        # --- wait for VMs to be ready (parallel) ---
        logger.info("[capture] waiting for all VMs to be ready...")
        with ThreadPoolExecutor(max_workers=num_containers) as pool:
            wait_futures = {pool.submit(_wait_vm_ready, port): i for i, port in enumerate(server_ports)}
            for fut in as_completed(wait_futures):
                i = wait_futures[fut]
                if not fut.result():
                    raise RuntimeError(f"VM {i} (port {server_ports[i]}) did not become ready in time")
                logger.info(f"[capture] VM {i} ready (port {server_ports[i]})")

        # --- parallel capture ---
        def _capture_one(i: int) -> tuple[list[str], list[dict]]:
            sub_save = str(Path(save_dir) / f"container_{i}")

            # Per-container log file alongside screenshots
            Path(sub_save).mkdir(parents=True, exist_ok=True)
            sink_id = logger.add(
                Path(sub_save) / "capture.log",
                filter=lambda r, _i=i: r["extra"].get("container") == _i,
                format="{time:HH:mm:ss.SSS} | {level:<7} | {message}",
                encoding="utf-8",
            )

            try:
                with logger.contextualize(container=i):
                    urls, history = capture_from_vm(
                        vm_ip="localhost",
                        server_port=server_ports[i],
                        n=n_per_container,
                        save_dir=sub_save,
                        explore=True,
                        app_description=app_description,
                        model_name=model_name,
                        base_url=base_url,
                        api_key=api_key,
                        focus_hint=assigned_roles[i],
                        app_launch_cmd=app_launch_cmd,
                        app_launch_wait=app_launch_wait,
                        enable_thinking=enable_thinking,
                    )
                    # Save action_history alongside screenshots for offline replay
                    if history:
                        import json as _json
                        ah_path = Path(sub_save) / "action_history.json"
                        with ah_path.open("w", encoding="utf-8") as _f:
                            _json.dump(history, _f, ensure_ascii=False, indent=2)
                        logger.info(f"[capture] container {i}: saved action_history ({len(history)} entries) → {ah_path}")
                    return urls, history
            finally:
                logger.remove(sink_id)

        with ThreadPoolExecutor(max_workers=num_containers) as pool:
            futures = {pool.submit(_capture_one, i): i for i in range(num_containers)}
            results: list[tuple[list[str], list[dict]]] = [([], [])] * num_containers
            for fut in as_completed(futures):
                idx = futures[fut]
                try:
                    results[idx] = fut.result()
                    logger.info(f"[capture] container {idx} done — {len(results[idx][0])} screenshot(s)")
                except Exception as e:
                    logger.error(f"[capture] container {idx} failed, skipping: {e}")

        all_urls: list[str] = [url for (urls, _) in results for url in urls]
        all_history: list[dict] = [h for (_, hist) in results for h in hist]
        logger.info(f"[capture] parallel capture done — {len(all_urls)} total screenshot(s)")
        return all_urls, all_history

    finally:
        for c in containers:
            if c is not None:
                _remove_container(c)
