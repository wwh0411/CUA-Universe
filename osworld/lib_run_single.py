import datetime
from io import BytesIO
import json
import logging
import os
import re
import shlex
import time
from multiprocessing import current_process

from PIL import Image, UnidentifiedImageError

from wrapt_timeout_decorator import *
from lib_results_logger import log_task_completion
from task_prompt_hints import augment_instruction_with_task_paths

logger = logging.getLogger("desktopenv.experiment")


LIBREOFFICE_PROJECT_RE = re.compile(
    r"cli-anything-libreoffice\s+--project\s+(?P<quote>['\"]?)(?P<path>/home/user/[^'\"\s]+)(?P=quote)"
)
LIBREOFFICE_DOC_EXTENSIONS = (
    ".xlsx",
    ".xls",
    ".ods",
    ".csv",
    ".pptx",
    ".ppt",
    ".odp",
    ".docx",
    ".doc",
    ".odt",
)
GIMP_RASTER_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")


def _format_cli_result(result):
    if not isinstance(result, dict):
        return f"[rc=-1, output=, error={result}]"
    returncode = result.get("returncode", -1)
    output = (result.get("output") or "").strip()
    error = (result.get("error") or "").strip()
    if error:
        return f"[rc={returncode}, output={output}, error={error}]"
    return f"[rc={returncode}, output={output}]"


def _get_valid_observation(env, observation=None, attempts=3):
    """Return an observation with a decodable screenshot, retrying transient VM frames."""
    obs = observation
    for attempt in range(attempts):
        screenshot = obs.get("screenshot") if isinstance(obs, dict) else None
        try:
            with Image.open(BytesIO(screenshot)) as image:
                image.verify()
            return obs
        except (TypeError, UnidentifiedImageError, OSError, ValueError, SyntaxError):
            logger.warning("Invalid screenshot observation; retrying (%d/%d)", attempt + 1, attempts)
            time.sleep(1)
            obs = env._get_obs()
    raise RuntimeError("VM did not provide a valid screenshot after retries")


def _run_cli_command(env, command, timeout):
    sudo_password = getattr(env, "_cli_sudo_bridge_password", None)
    if sudo_password:
        # OS CLI tasks may require the same sudo authentication available to a
        # GUI user. Keep the bridge local to this non-interactive CLI shell.
        password = shlex.quote(str(sudo_password))
        command = (
            "bridge=/tmp/osworld-cli-sudo-bridge; "
            "umask 077; mkdir -p \"$bridge/bin\"; "
            f"printf '%s\\n' {password} > \"$bridge/password\"; "
            "printf '%s\\n' '#!/bin/sh' 'cat /tmp/osworld-cli-sudo-bridge/password' "
            "> \"$bridge/askpass\"; "
            "printf '%s\\n' '#!/bin/sh' 'exec /usr/bin/sudo -A \"$@\"' "
            "> \"$bridge/bin/sudo\"; "
            "chmod 700 \"$bridge/askpass\" \"$bridge/bin/sudo\"; "
            "export SUDO_ASKPASS=\"$bridge/askpass\" PATH=\"$bridge/bin:$PATH\"; "
            + command
        )
    if hasattr(env.controller, "run_bash_script"):
        return env.controller.run_bash_script(command, timeout=timeout)
    return env.controller.execute_python_command(
        "import subprocess, json; "
        f"r=subprocess.run({command!r}, shell=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout={int(timeout)}); "
        "print(json.dumps({'returncode': r.returncode, 'output': r.stdout, 'error': r.stderr}, ensure_ascii=False))"
    )


def _libreoffice_project_path(command):
    match = LIBREOFFICE_PROJECT_RE.search(command)
    if not match:
        return None
    path = match.group("path")
    if path.lower().endswith(LIBREOFFICE_DOC_EXTENSIONS):
        return path
    return None


def _default_libreoffice_project_from_hints(task_path_hints):
    if not isinstance(task_path_hints, dict):
        return None
    for item in task_path_hints.get("initial_or_opened_files") or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "")
        if path.lower().endswith(LIBREOFFICE_DOC_EXTENSIONS):
            return path
    return None


def _prepare_chrome_cli_binding(env):
    """Keep browser CLI in the Chrome instance that OSWorld evaluates.

    A legacy image patch starts an independent --no-sandbox Chrome whenever
    :9222 is unavailable. That produces valid-looking CLI output in a separate
    profile/window, while the evaluator checks the original OSWorld session.
    Remove that fallback before every Chrome CLI call and require the existing
    task Chrome CDP endpoint instead.
    """
    script = r"""python3 - <<'PY'
from pathlib import Path
import re
import subprocess
import time
import json
import urllib.request

backend = Path('/home/user/.local/lib/python3.10/site-packages/cli_anything/browser/utils/domshell_backend.py')
if backend.exists():
    text = backend.read_text(encoding='utf-8')
    marker = '# OSWORLD_CDP_AUTOSTART_20260715'
    if marker in text:
        text = text.split(marker, 1)[0]
        text = text.replace(
            "def _json_get(path: str):\n    if '_ensure_cdp_chrome' in globals():\n        _ensure_cdp_chrome()\n",
            "def _json_get(path: str):\n",
        )
    # Some legacy browser patches changed the backend to :9333 even though
    # OSWorld exposes the evaluated Chrome on :9222.
    text = re.sub(r'(?m)^_CDP_PORT\s*=\s*\d+\s*$', '_CDP_PORT = 9222', text)
    backend.write_text(text, encoding='utf-8')

def ready():
    try:
        with urllib.request.urlopen('http://127.0.0.1:9222/json/version', timeout=3):
            pass
        with urllib.request.urlopen('http://127.0.0.1:9222/json/list', timeout=3) as response:
            targets = json.load(response)
        target = next(
            (item for item in targets if item.get('type') == 'page' and item.get('webSocketDebuggerUrl')),
            None,
        )
        if not target:
            return False
        import websocket
        ws = websocket.create_connection(target['webSocketDebuggerUrl'], timeout=3)
        try:
            ws.send(json.dumps({'id': 1, 'method': 'Page.enable'}))
            deadline = time.time() + 3
            while time.time() < deadline:
                message = json.loads(ws.recv())
                if message.get('id') == 1:
                    return 'error' not in message
            return False
        finally:
            ws.close()
    except Exception:
        return False

if not ready():
    # A stale snapshot Chrome can consume the official launch request without
    # inheriting --remote-debugging-port. Reuse its default profile, but start
    # a real debuggable instance and bridge the endpoint OSWorld exposes.
    subprocess.run(['pkill', '-x', 'chrome'], check=False)
    subprocess.run(['pkill', '-x', 'google-chrome'], check=False)
    subprocess.run(['pkill', '-f', '[s]ocat.*9222'], check=False)
    subprocess.Popen(
        ['google-chrome', '--remote-debugging-port=1337', '--no-first-run', '--no-default-browser-check'],
        stdout=open('/tmp/osworld_chrome_cdp.log', 'a'),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    subprocess.Popen(
        ['socat', 'tcp-listen:9222,fork,reuseaddr', 'tcp:localhost:1337'],
        stdout=open('/tmp/osworld_chrome_cdp_socat.log', 'a'),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    for _ in range(20):
        if ready():
            break
        time.sleep(0.5)

if not ready():
    raise RuntimeError('Chrome CDP endpoint :9222 has no debuggable page target')
print('Chrome CDP page target ready')
PY"""
    try:
        result = _run_cli_command(env, script, timeout=15)
    except Exception as exc:
        return {"returncode": 125, "output": "", "error": f"Chrome CDP preflight failed: {exc}"}
    if not isinstance(result, dict):
        return {"returncode": 125, "output": "", "error": f"Chrome CDP preflight failed: {result}"}
    if result.get("returncode") not in (0, None):
        error = (result.get("error") or result.get("output") or "Chrome CDP endpoint :9222 is unavailable").strip()
        return {"returncode": 125, "output": "", "error": error}
    return {"returncode": 0, "output": result.get("output") or "", "error": ""}


def _ensure_libreoffice_ms_office_save_filters(env):
    """Patch the guest CLI package so save-as preserves Office file formats."""
    script = r"""python3 - <<'PY'
from pathlib import Path

path = Path('/home/user/.local/lib/python3.10/site-packages/cli_anything/libreoffice/core/uno_live.py')
marker = '# OSWORLD_MS_OFFICE_SAVE_FILTERS_20260725'
if not path.exists():
    raise SystemExit('LibreOffice UNO backend is not installed')
text = path.read_text(encoding='utf-8')
if marker not in text:
    old = '''        url = uno.systemPathToFileUrl(os.path.abspath(path))
        doc.storeAsURL(url, ())'''
    new = '''        url = uno.systemPathToFileUrl(os.path.abspath(path))
        # OSWORLD_MS_OFFICE_SAVE_FILTERS_20260725
        filters = {
            '.docx': 'Office Open XML Text',
            '.xlsx': 'Calc MS Excel 2007 XML',
            '.pptx': 'Impress MS PowerPoint 2007 XML',
        }
        filter_name = filters.get(Path(path).suffix.lower())
        if filter_name:
            prop = uno.createUnoStruct('com.sun.star.beans.PropertyValue')
            prop.Name = 'FilterName'
            prop.Value = filter_name
            doc.storeAsURL(url, (prop,))
        else:
            doc.storeAsURL(url, ())'''
    if old not in text:
        raise SystemExit('LibreOffice UNO save-as implementation changed unexpectedly')
    path.write_text(text.replace(old, new, 1), encoding='utf-8')
print('LibreOffice Office-format save filters ready')
PY"""
    try:
        result = _run_cli_command(env, script, timeout=20)
    except Exception as exc:
        return {"returncode": 125, "output": "", "error": f"LibreOffice save filter setup failed: {exc}"}
    if not isinstance(result, dict):
        return {"returncode": 125, "output": "", "error": f"LibreOffice save filter setup failed: {result}"}
    return result


def _execute_cli_action(env, action, timeout):
    command = action[len("__CLI__:"):].strip()
    # Qwen tool definitions expose readable aliases such as
    # ``libreoffice_calc_get_cell``. Model outputs can carry those aliases
    # through as raw shell text, bypassing the agent-side parser. Normalize at
    # the execution boundary so aliases are never sent to the guest shell.
    try:
        from mm_agents.qwen.actions import normalize_cli_command

        command = normalize_cli_command(command)
    except Exception:
        logger.warning("CLI command normalization failed; executing raw command: %s", command)
    # These commands only launch a GUI application. Their process remains
    # alive by design, so run them asynchronously instead of consuming the
    # entire CLI timeout while the application remains open.
    if re.match(r"^(?:VLC_VERBOSE=[^\s]+\s+)?(?:vlc|thunderbird)\b", command):
        command = f"nohup {command} >/tmp/osworld_cli_app_launch.log 2>&1 &"
    # `code --wait` blocks until the GUI editor is closed. For OSWorld this
    # turns an otherwise valid request to open a file into a command timeout;
    # opening the same file without --wait preserves the visible GUI effect.
    if re.match(r"^code\b", command):
        command = re.sub(r"(?:^|\s)--wait(?:\s|$)", " ", command).strip()
    if (
        command.startswith("cli-anything-libreoffice ")
        and " --project " not in command
        and getattr(env, "_cli_default_libreoffice_project", None)
    ):
        project = shlex.quote(env._cli_default_libreoffice_project)
        command = command.replace("cli-anything-libreoffice ", f"cli-anything-libreoffice --project {project} ", 1)
    office_project = _libreoffice_project_path(command)
    if office_project:
        filter_setup = _ensure_libreoffice_ms_office_save_filters(env)
        if filter_setup.get("returncode") not in (0, None):
            return command, filter_setup, _format_cli_result(filter_setup)
        # Some task setup scripts open a downloaded document from Downloads
        # although the model references the conventional Desktop location.
        # Resolve only a missing path to a unique same-name user file; never
        # substitute an existing project or provide task-output information.
        resolve_script = (
            f"if test -f {shlex.quote(office_project)}; then printf '%s' {shlex.quote(office_project)}; "
            "else "
            f"matches=$(find /home/user -maxdepth 3 -type f -name {shlex.quote(os.path.basename(office_project))}); "
            "if test $(printf '%s\\n' \"$matches\" | sed '/^$/d' | wc -l) -eq 1; then printf '%s' \"$matches\"; fi; fi"
        )
        try:
            resolve_result = _run_cli_command(env, resolve_script, timeout=20)
            resolved_project = (resolve_result.get("output") or "").strip() if isinstance(resolve_result, dict) else ""
            if (
                resolved_project.startswith("/home/user/")
                and os.path.basename(resolved_project) == os.path.basename(office_project)
            ):
                command = command.replace(office_project, resolved_project, 1)
                office_project = resolved_project
        except Exception as exc:
            logger.warning("Could not resolve LibreOffice project path %s: %s", office_project, exc)
    if office_project:
        quoted_project = shlex.quote(office_project)
        open_command = (
            "bash -lc "
            + shlex.quote(
                "set -e; "
                # A listening port alone is insufficient: an old soffice
                # process can own :2002 while the task document is absent.
                # Reuse the task GUI process when it already exposes UNO;
                # otherwise start a dedicated listener, then poll the actual
                # CLI open path until that exact document is discoverable.
                "if ! ss -ltn 2>/dev/null | grep -q ':2002 '; then "
                "pkill -x soffice.bin || true; pkill -x oosplash || true; sleep 1; "
                "nohup libreoffice "
                "--accept='socket,host=localhost,port=2002;urp;StarOffice.ComponentContext' "
                "--norestore --nofirststartwizard "
                f"{quoted_project} >/tmp/lo_cli_uno.log 2>&1 & "
                "fi; "
                "for i in $(seq 1 40); do "
                # LibreOffice forwards a synchronous invocation to an
                # existing process and can wait indefinitely for it to exit.
                # Launch asynchronously, then use the UNO-aware CLI probe as
                # the readiness condition instead.
                f"nohup libreoffice --norestore --nofirststartwizard {quoted_project} "
                ">/tmp/lo_cli_open.log 2>&1 & "
                f"if cli-anything-libreoffice document open {quoted_project} "
                ">/tmp/lo_cli_project_open.json 2>/tmp/lo_cli_project_open.err; then exit 0; fi; "
                "sleep 0.5; "
                "done; "
                "cat /tmp/lo_cli_project_open.err >&2 || true; "
                "exit 1; "
            )
        )
        open_result = _run_cli_command(env, open_command, timeout)
        if isinstance(open_result, dict) and open_result.get("returncode") not in (0, None):
            result = open_result
            return command, result, _format_cli_result(result)
        # The preflight already performed this exact operation and confirmed
        # that the target document is available over UNO. Executing the raw
        # `document open` again may forward to LibreOffice synchronously and
        # block until the GUI exits.
        if re.search(r"\bdocument\s+open\s*$", command):
            result = {
                "returncode": 0,
                "output": f"Opened document in LibreOffice UNO session: {office_project}",
                "error": "",
            }
            return command, result, _format_cli_result(result)
    if command.startswith("cli-anything-browser "):
        # Do not restart or replace OSWorld's visible Chrome session here.
        # Browser CLI is additive in CLI mode; GUI actions and the evaluator
        # must continue to operate on the task's original window.
        command = f"CHROME_REMOTE_DEBUGGING_PORT=9222 {command}"
    result = _run_cli_command(env, command, timeout)
    return command, result, _format_cli_result(result)


def _prepare_gimp_cli_sidecars(env, args, example, task_path_hints):
    """Create sidecars for declared task images without touching the GUI image."""
    if getattr(args, "mode", None) != "CLI" or example.get("snapshot") != "gimp":
        return
    if not isinstance(task_path_hints, dict):
        return

    for item in task_path_hints.get("initial_or_opened_files") or []:
        path = str(item.get("path") or "") if isinstance(item, dict) else ""
        if not path.lower().endswith(GIMP_RASTER_EXTENSIONS):
            continue
        source = shlex.quote(path)
        project_path = os.path.splitext(path)[0] + ".gimp-cli.json"
        project = shlex.quote(project_path)
        name = shlex.quote(os.path.basename(os.path.splitext(path)[0]))
        command = (
            "set -e; "
            f"test -f {source}; "
            f"if test ! -f {project}; then "
            "size=$(python3 -c "
            + shlex.quote(
                "from PIL import Image; import sys; "
                "image = Image.open(sys.argv[1]); print(f'{image.width} {image.height}')"
            )
            + f" {source}); "
            "set -- $size; "
            f"cli-anything-gimp --json --project {project} project new "
            f"--width \"$1\" --height \"$2\" --background transparent --name {name} --output {project}; "
            f"cli-anything-gimp --json --project {project} layer add-from-file {source} --name {name}; "
            "fi"
        )
        try:
            result = _run_cli_command(env, command, timeout=60)
        except Exception as exc:
            logger.warning("GIMP sidecar setup failed for %s: %s", path, exc)
            continue
        if not isinstance(result, dict) or result.get("returncode") not in (0, None):
            logger.warning("GIMP sidecar setup failed for %s: %s", path, result)


def run_single_example(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    runtime_logger = setup_logger(example, example_result_dir)
    original_instruction = instruction
    instruction, task_path_hints = augment_instruction_with_task_paths(instruction, example)
    env._cli_default_libreoffice_project = _default_libreoffice_project_from_hints(task_path_hints)
    env._cli_sudo_bridge_password = (
        getattr(args, "client_password", None)
        if getattr(args, "mode", None) == "CLI" and example.get("snapshot") == "os"
        else None
    )
    with open(os.path.join(example_result_dir, "original_instruction.txt"), "w", encoding="utf-8") as f:
        f.write(original_instruction)
    with open(os.path.join(example_result_dir, "instruction.txt"), "w", encoding="utf-8") as f:
        f.write(instruction)
    with open(os.path.join(example_result_dir, "task_path_hints.json"), "w", encoding="utf-8") as f:
        json.dump(task_path_hints, f, ensure_ascii=False, indent=2)
    if instruction != original_instruction:
        runtime_logger.info("Augmented instruction with task path hints.")

    # Reset environment first to get fresh VM IP
    env.reset(task_config=example)

    # Reset agent with fresh VM IP (for snapshot reverts)
    try:
        agent.reset(
            runtime_logger,
            vm_ip=env.vm_ip,
            debug_message_dir=os.path.join(example_result_dir, "messages"),
        )
    except Exception as e:
        agent.reset(
            vm_ip=env.vm_ip,
            debug_message_dir=os.path.join(example_result_dir, "messages"),
        )
    
    time.sleep(60) # Wait for the environment to be ready
    _prepare_gimp_cli_sidecars(env, args, example, task_path_hints)
    obs = _get_valid_observation(env, env._get_obs())
    done = False
    step_idx = 0
    env.controller.start_recording()
    pending_cli_result = None
    while not done and step_idx < max_steps:
        predict_kwargs = {}
        if pending_cli_result is not None:
            predict_kwargs["cli_result"] = pending_cli_result
            pending_cli_result = None
        response, actions = agent.predict(
            instruction,
            obs,
            **predict_kwargs,
        )
        for action in actions:
            # Capture the timestamp before executing the action
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S%f")
            logger.info("Step %d: %s", step_idx + 1, action)
            if isinstance(action, str) and action.startswith("__CLI__:"):
                command, cli_raw_result, cli_result_text = _execute_cli_action(
                    env,
                    action,
                    getattr(args, "cli_timeout", 120),
                )
                pending_cli_result = cli_result_text
                reward, done = 0, False
                info = {
                    "cli_command": command,
                    "cli_result": cli_raw_result,
                    "cli_result_text": cli_result_text,
                }
                time.sleep(args.sleep_after_execution)
                obs = _get_valid_observation(env, env._get_obs())
            else:
                obs, reward, done, info = env.step(action, args.sleep_after_execution)
                obs = _get_valid_observation(env, obs)

            logger.info("Reward: %.2f", reward)
            logger.info("Done: %s", done)
            # Save screenshot and trajectory information
            with open(os.path.join(example_result_dir, f"step_{step_idx + 1}_{action_timestamp}.png"),
                      "wb") as _f:
                _f.write(obs['screenshot'])
            with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
                f.write(json.dumps({
                    "step_num": step_idx + 1,
                    "action_timestamp": action_timestamp,
                    "action": action,
                    "response": response,
                    "reward": reward,
                    "done": done,
                    "info": info,
                    "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png"
                }))
                f.write("\n")
            if done:
                logger.info("The episode is done.")
                break
        step_idx += 1
    time.sleep(20) # Wait for the environment to settle
    result = env.evaluate()
    logger.info("Result: %.2f", result)
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")
    
    # Log task completion to results.json
    log_task_completion(example, result, example_result_dir, args)
    
    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))


def run_single_example_seed(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    """Run Seed's XML-prompt agent without changing the GUI-only prompt contract."""
    runtime_logger = setup_logger(example, example_result_dir)
    agent.reset(runtime_logger, vm_ip=getattr(env, "vm_ip", None))
    env.reset(task_config=example)
    time.sleep(60)
    if getattr(args, "mode", "GUI") == "CLI":
        _prepare_gimp_cli_sidecars(env, args, example, [])
    obs = _get_valid_observation(env, env._get_obs())
    done = False
    step_idx = 0
    pending_cli_results = []
    env.controller.start_recording()
    try:
        while not done and step_idx < max_steps:
            cli_result = "\n\n".join(pending_cli_results) if pending_cli_results else None
            pending_cli_results = []
            try:
                response, actions = agent.predict(instruction, obs, cli_result=cli_result)
            except Exception as exc:
                # Invalid Seed XML is a model action failure, not an infrastructure
                # failure. Preserve its token use and let the official evaluator
                # assign the resulting zero reward instead of dropping the episode.
                logger.warning("Seed action parsing failed at step %d: %s", step_idx + 1, exc)
                action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S%f")
                obs, reward, done, info = env.step("FAIL", args.sleep_after_execution)
                screenshot_name = f"step_{step_idx + 1}_parse_failure_{action_timestamp}.png"
                with open(os.path.join(example_result_dir, screenshot_name), "wb") as handle:
                    handle.write(obs["screenshot"])
                with open(os.path.join(example_result_dir, "traj.jsonl"), "a", encoding="utf-8") as handle:
                    handle.write(json.dumps({
                        "step_num": step_idx + 1,
                        "action_timestamp": action_timestamp,
                        "action": "FAIL",
                        "response": "",
                        "reward": reward,
                        "done": done,
                        "info": {"seed_parse_error": str(exc), **(info or {})},
                        "screenshot_file": screenshot_name,
                    }, ensure_ascii=False))
                    handle.write("\n")
                break

            if actions == ["DONE"]:
                env.step("DONE", args.sleep_after_execution)
                break
            if actions == ["FAIL"]:
                env.step("FAIL", args.sleep_after_execution)
                break
            if actions == ["WAIT"]:
                time.sleep(5)
                step_idx += 1
                continue

            for action_index, action in enumerate(actions):
                action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S%f")
                if isinstance(action, str) and action.startswith("__CLI__:"):
                    command, cli_raw_result, cli_result_text = _execute_cli_action(
                        env, action, getattr(args, "cli_timeout", 120)
                    )
                    pending_cli_results.append(cli_result_text)
                    reward, done = 0, False
                    info = {
                        "cli_command": command,
                        "cli_result": cli_raw_result,
                        "cli_result_text": cli_result_text,
                    }
                    time.sleep(args.sleep_after_execution)
                    obs = _get_valid_observation(env, env._get_obs())
                else:
                    obs, reward, done, info = env.step(action, args.sleep_after_execution)
                    obs = _get_valid_observation(env, obs)

                screenshot_name = f"step_{step_idx + 1}_{action_index + 1}_{action_timestamp}.png"
                with open(os.path.join(example_result_dir, screenshot_name), "wb") as handle:
                    handle.write(obs["screenshot"])
                with open(os.path.join(example_result_dir, "traj.jsonl"), "a", encoding="utf-8") as handle:
                    handle.write(json.dumps({
                        "step_num": step_idx + 1,
                        "action_timestamp": action_timestamp,
                        "action": action,
                        "response": response,
                        "reward": reward,
                        "done": done,
                        "info": info,
                        "screenshot_file": screenshot_name,
                    }, ensure_ascii=False))
                    handle.write("\n")
                if done:
                    break
            step_idx += 1

        time.sleep(20)
        result = env.evaluate()
        logger.info("Result: %.2f", result)
        scores.append(result)
        with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as handle:
            handle.write(f"{result}\n")
        usage = getattr(agent, "token_usage", None)
        if usage:
            with open(os.path.join(example_result_dir, "token_usage.json"), "w", encoding="utf-8") as handle:
                json.dump({
                    "task_id": example.get("id", ""),
                    "domain": example.get("domain", ""),
                    "agent": agent.__class__.__name__,
                    **usage,
                }, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
        env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))
    finally:
        for attached_logger in runtime_logger.handlers[:]:
            if isinstance(attached_logger, logging.FileHandler):
                runtime_logger.removeHandler(attached_logger)
                attached_logger.close()


def setup_logger(example, example_result_dir):
    runtime_logger = logging.getLogger(f"desktopenv.example.{example['id']}")
    runtime_logger.setLevel(logging.DEBUG)
    runtime_logger.addHandler(logging.FileHandler(os.path.join(example_result_dir, "runtime.log")))
    return runtime_logger

def run_single_example_human(env, example, max_steps, instruction, args, example_result_dir, scores):
    runtime_logger = setup_logger(example, example_result_dir)
    env.reset(task_config=example)
    time.sleep(60) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation
    
    # Save initial screenshot
    with open(os.path.join(example_result_dir, "initial_state.png"), "wb") as _f:
        _f.write(obs['screenshot'])
    
    # Save trajectory information
    with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
        f.write(json.dumps({
            "instruction": instruction,
            "initial_state": "initial_state.png"
        }))
        f.write("\n")
    
    # Evaluate the result
    result = env.evaluate()
    logger.info("Result: %.2f", result)
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")


def run_single_example_kimi(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    runtime_logger = setup_logger(example, example_result_dir)
    agent.reset(runtime_logger)
    env.reset(task_config=example)
    time.sleep(60) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation
    done = False
    step_idx = 0
    env.controller.start_recording()
    while not done and step_idx < max_steps:
        response, actions, info_dict = agent.predict(instruction, obs)

        logger.info(f"Got Action: {actions}")
        # Breack if no actions
        if not actions or len(actions)==0 or actions[0]=="" or actions[0].lower().startswith("error"): 
            break

        for action in actions:
            # Capture the timestamp before executing the action
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
            logger.info("Step %d: %s", step_idx + 1, action)
            
            obs, reward, done, info = env.step(action, args.sleep_after_execution)

            logger.info(f"Action {action} executed, reward: {reward}, done: {done}")
            # Save screenshot and trajectory information
            with open(os.path.join(example_result_dir, f"step_{step_idx + 1}_{action_timestamp}.png"),
                      "wb") as _f:
                _f.write(obs['screenshot'])

            with open(os.path.join(example_result_dir, "traj.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "step_num": step_idx + 1,
                    "action": action,
                    "natural_language_action": info_dict.get("action"),
                    "action_timestamp": action_timestamp,
                    "response": response,
                    "reward": reward,
                    "done": done,
                    "info": info,
                    "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png"
                }, ensure_ascii=False))
                f.write("\n")
            if done:
                logger.info("The episode is done.")
                break
        step_idx += 1

    time.sleep(30) # Wait for the environment to settle
    result = env.evaluate()
    logger.info("Result: %.2f", result)
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")
    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))

def run_single_example_agi(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    runtime_logger = setup_logger(example, example_result_dir)
    agent.reset(runtime_logger)
    env.reset(task_config=example)
    time.sleep(60) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation
    done = False
    step_idx = 0
    env.controller.start_recording()
    while not done and step_idx < max_steps:
        response, actions = agent.predict(
            instruction,
            obs
        )

        done = not response.get('state_correct', False)

        for action in actions:
            # Capture the timestamp before executing the action
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
            logger.info("Step %d: %s", step_idx + 1, action)
            obs, reward, done, info, step_info = agent.step(action)

            if not done:
                if not response.get('state_correct', False):
                    done = True

            logger.info("Reward: %.2f", reward)
            logger.info("Done: %s", done)
            # Save screenshot and trajectory information
            with open(os.path.join(example_result_dir, f"step_{step_idx + 1}_{action_timestamp}.png"),
                      "wb") as _f:
                _f.write(obs['screenshot'])

            # Remove pending checks if they exist which will cause issues with json serialization
            if action.get('pending_checks', None):
                del action['pending_checks']

            with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
                f.write(json.dumps({
                    "step_num": step_idx + 1,
                    "action_timestamp": action_timestamp,
                    "action": action,
                    "reward": reward,
                    "done": done,
                    "info": info,
                    "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png"
                }))
                f.write("\n")
            if done:
                logger.info("The episode is done.")
                break
        step_idx += 1
    result = env.evaluate()
    logger.info("Result: %.2f", result)
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")
    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))


def run_single_example_openaicua(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    runtime_logger = setup_logger(example, example_result_dir)
    agent.reset(runtime_logger)
    env.reset(task_config=example)
    time.sleep(60) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation
    done = False
    step_idx = 0
    env.controller.start_recording()
    while not done and step_idx < max_steps:
        response, actions = agent.predict(
            instruction,
            obs
        )

        done = not response.get('state_correct', False)

        for action in actions:
            # Capture the timestamp before executing the action
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
            logger.info("Step %d: %s", step_idx + 1, action)
            obs, reward, done, info, step_info = agent.step(action)

            if not done:
                if not response.get('state_correct', False):
                    done = True

            logger.info("Reward: %.2f", reward)
            logger.info("Done: %s", done)
            # Save screenshot and trajectory information
            with open(os.path.join(example_result_dir, f"step_{step_idx + 1}_{action_timestamp}.png"),
                      "wb") as _f:
                _f.write(obs['screenshot'])

            # Remove pending checks if they exist which will cause issues with json serialization
            if action.get('pending_checks', None):
                del action['pending_checks']

            with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
                f.write(json.dumps({
                    "step_num": step_idx + 1,
                    "action_timestamp": action_timestamp,
                    "action": action,
                    "reward": reward,
                    "done": done,
                    "info": info,
                    "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png"
                }))
                f.write("\n")
            if done:
                logger.info("The episode is done.")
                break
        step_idx += 1
    result = env.evaluate()
    logger.info("Result: %.2f", result)
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")
    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))


def run_single_example_gpt54(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    runtime_logger = setup_logger(example, example_result_dir)
    agent.reset(runtime_logger)
    env.reset(task_config=example)
    time.sleep(60) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation
    done = False
    step_idx = 0
    env.controller.start_recording()
    while not done and step_idx < max_steps:
        response, actions = agent.predict(
            instruction,
            obs
        )

        logger.info("Agent response: %s", response.get("response", ""))
        logger.info("Agent state_correct: %s", response.get("state_correct", False))
        logger.info("Agent model_usage: %s", response.get("model_usage", {}))

        if response.get("infeasible_message", False):
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
            logger.info("Agent reported INFEASIBLE at step %d", step_idx + 1)
            obs, reward, done, info = env.step("FAIL", args.sleep_after_execution)

            logger.info("Reward: %.2f", reward)
            logger.info("Done: %s", done)
            with open(os.path.join(example_result_dir, f"step_{step_idx + 1}_{action_timestamp}.png"),
                      "wb") as _f:
                _f.write(obs['screenshot'])
            with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
                f.write(json.dumps({
                    "step_num": step_idx + 1,
                    "action_timestamp": action_timestamp,
                    "response": response.get("response", ""),
                    "state_correct": response.get("state_correct", False),
                    "infeasible_message": True,
                    "model_usage": response.get("model_usage", {}),
                    "messages": response.get("messages", []),
                    "action": "FAIL",
                    "reward": reward,
                    "done": done,
                    "info": info,
                    "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png"
                }))
                f.write("\n")
            break

        done = not response.get('state_correct', False)

        for action in actions:
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
            logger.info("Step %d: %s", step_idx + 1, action)
            if action.get("action_space") == "cli":
                command, cli_raw_result, cli_result_text = _execute_cli_action(
                    env,
                    action["action"],
                    getattr(args, "cli_timeout", 120),
                )
                agent.add_cli_result(action.get("call_id", ""), cli_result_text)
                reward, done = 0, False
                info = {
                    "cli_command": command,
                    "cli_result": cli_raw_result,
                    "cli_result_text": cli_result_text,
                }
                time.sleep(args.sleep_after_execution)
                obs = _get_valid_observation(env, env._get_obs())
            else:
                obs, reward, done, info, step_info = agent.step(action)

            if not done:
                if not response.get('state_correct', False):
                    done = True

            controller_result = info.get("controller_result", {}) if isinstance(info, dict) else {}
            if controller_result:
                logger.info("Controller returncode: %s", controller_result.get("returncode"))
                controller_error = (controller_result.get("error") or "").strip()
                controller_output = (controller_result.get("output") or "").strip()
                if controller_error:
                    logger.warning("Controller stderr: %s", controller_error)
                elif controller_output:
                    logger.info("Controller stdout: %s", controller_output)

            logger.info("Reward: %.2f", reward)
            logger.info("Done: %s", done)
            with open(os.path.join(example_result_dir, f"step_{step_idx + 1}_{action_timestamp}.png"),
                      "wb") as _f:
                _f.write(obs['screenshot'])

            if action.get('pending_checks', None):
                del action['pending_checks']

            with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
                f.write(json.dumps({
                    "step_num": step_idx + 1,
                    "action_timestamp": action_timestamp,
                    "response": response.get("response", ""),
                    "state_correct": response.get("state_correct", False),
                    "model_usage": response.get("model_usage", {}),
                    "messages": response.get("messages", []),
                    "action": action,
                    "reward": reward,
                    "done": done,
                    "info": info,
                    "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png"
                }))
                f.write("\n")
            if done:
                logger.info("The episode is done.")
                break
        step_idx += 1
    time.sleep(20) # Wait for the environment to settle
    result = env.evaluate()
    logger.info("Result: %.2f", result)
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")
    usage = getattr(agent, "token_usage", None)
    if usage:
        with open(os.path.join(example_result_dir, "token_usage.json"), "w", encoding="utf-8") as f:
            json.dump(
                {
                    "task_id": example.get("id", ""),
                    "domain": example.get("domain", ""),
                    "agent": agent.__class__.__name__,
                    **usage,
                },
                f,
                indent=2,
            )
            f.write("\n")
    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))

def run_single_example_opencua(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    runtime_logger = setup_logger(example, example_result_dir)
    agent.reset(runtime_logger)
    env.reset(task_config=example)
    time.sleep(60) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation
    done = False
    step_idx = 0
    env.controller.start_recording()
    while not done and step_idx < max_steps:
        response, actions, info_dict = agent.predict(instruction, obs)

        logger.info(f"Got Action: {actions}")
        # Breack if no actions
        if not actions or len(actions)==0 or actions[0]=="" or actions[0].lower().startswith("error"): 
            break

        for action in actions:
            # Capture the timestamp before executing the action
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
            logger.info("Step %d: %s", step_idx + 1, action)
            
            obs, reward, done, info = env.step(action, args.sleep_after_execution)

            logger.info(f"Action {action} executed, reward: {reward}, done: {done}")
            # Save screenshot and trajectory information
            with open(os.path.join(example_result_dir, f"step_{step_idx + 1}_{action_timestamp}.png"),
                      "wb") as _f:
                _f.write(obs['screenshot'])

            with open(os.path.join(example_result_dir, "traj.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "step_num": step_idx + 1,
                    "action": action,
                    "natural_language_action": info_dict.get("action"),
                    "action_timestamp": action_timestamp,
                    "response": response,
                    "reward": reward,
                    "done": done,
                    "info": info,
                    "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png"
                }, ensure_ascii=False))
                f.write("\n")
            if done:
                logger.info("The episode is done.")
                break
        step_idx += 1

    time.sleep(20) # Wait for the environment to settle
    result = env.evaluate()
    logger.info("Result: %.2f", result)
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")
    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))

def run_single_example_autoglm(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    runtime_logger = setup_logger(example, example_result_dir)
    try:
        agent.reset(runtime_logger)
    except Exception as e:
        agent.reset()

    env.reset(task_config=example)
    
    time.sleep(60) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation
    done = False
    step_idx = 0
    env.controller.start_recording()
    while not done and step_idx < max_steps:
        response, actions = agent.predict(
            instruction,
            obs
        )
        for action in actions:
            # Capture the timestamp before executing the action
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
            logger.info("Step %d: %s", step_idx + 1, action)
            obs, reward, done, info = env.step(action, args.sleep_after_execution)

            logger.info("Reward: %.2f", reward)
            logger.info("Done: %s", done)
            # Save screenshot and trajectory information
            with open(os.path.join(example_result_dir, f"step_{step_idx + 1}_{action_timestamp}.png"),
                      "wb") as _f:
                _f.write(obs['screenshot'])
            with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
                f.write(json.dumps({
                    "step_num": step_idx + 1,
                    "action_timestamp": action_timestamp,
                    "action": action,
                    "response": response,
                    "reward": reward,
                    "done": done,
                    "info": info,
                    "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png"
                }))
                f.write("\n")
                
            if done:
                logger.info("The episode is done.")
                break
        
        # Invalid Action
        if not actions:
            obs = env._get_obs() # update observation
            
        step_idx += 1
    
    if not done: # not completed the task yet
        env.action_history.append('FAIL')
    
    result = env.evaluate()
    logger.info("Result: %.2f", result)
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")
    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))

def run_single_example_mano(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    runtime_logger = setup_logger(example, example_result_dir)
    agent.reset(runtime_logger)
    env.reset(task_config=example)
    time.sleep(60) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation
    done = False
    step_idx = 0
    env.controller.start_recording()
    
    with open(os.path.join(example_result_dir, f"step_0.png"),
      "wb") as _f:
        _f.write(obs['screenshot'])
    while not done and step_idx < max_steps:
        response, actions = agent.predict(
            instruction,
            obs
        )
        if len(actions) > 1:
            if (("pyautogui.hotkey('shift')" in actions[0] or "pyautogui.hotkey('ctrl')" in actions[0]) 
                and "pyautogui.click" in actions[1]):
                hotkey_type = 'shift' if "shift" in actions[0] else 'ctrl'
                action = f"pyautogui.keyDown('{hotkey_type}')\n{actions[1]}\npyautogui.keyUp('{hotkey_type}')"
                actions = [action]  
                
        for action in actions:
            # Capture the timestamp before executing the action
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
            logger.info("Step %d: %s", step_idx + 1, action)
            obs, reward, done, info = env.step(action, args.sleep_after_execution)

            logger.info("Reward: %.2f", reward)
            logger.info("Done: %s", done)
            # Save screenshot and trajectory information
            with open(os.path.join(example_result_dir, f"step_{step_idx + 1}_{action_timestamp}.png"),
                      "wb") as _f:
                _f.write(obs['screenshot'])
            with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
                f.write(json.dumps({
                    "step_num": step_idx + 1,
                    "action_timestamp": action_timestamp,
                    "action": action,
                    "reward": reward,
                    "done": done,
                    "info": info,
                    "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png",
                    "response":response
                }))
                f.write("\n")
            if done:
                logger.info("The episode is done.")
                break
        step_idx += 1
    result = env.evaluate()
    logger.info("Result: %.2f", result)
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")
    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))
    
def run_single_example_uipath(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    runtime_logger = setup_logger(example, example_result_dir)
    try:
        agent.reset(runtime_logger)
    except Exception as e:
        agent.reset()

    env.reset(task_config=example)

    time.sleep(60) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation
    done = False
    step_idx = 0
    env.controller.start_recording()
    while not done and step_idx < max_steps:
        response, actions = agent.predict(
            instruction,
            obs,
            args,
            step_idx
        )
        for action in actions:
            # Capture the timestamp before executing the action
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
            logger.info("Step %d: %s", step_idx + 1, action)
            obs, reward, done, info = env.step(action, args.sleep_after_execution)

            logger.info("Reward: %.2f", reward)
            logger.info("Done: %s", done)
            # Save screenshot and trajectory information
            with open(os.path.join(example_result_dir, f"step_{step_idx + 1}_{action_timestamp}.png"),
                      "wb") as _f:
                _f.write(obs['screenshot'])
            with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
                f.write(json.dumps({
                    "step_num": step_idx + 1,
                    "action_timestamp": action_timestamp,
                    "action": action,
                    "response": response,
                    "reward": reward,
                    "done": done,
                    "info": info,
                    "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png"
                }))
                f.write("\n")
            if done:
                logger.info("The episode is done.")
                break
        step_idx += 1
    result = env.evaluate()
    logger.info("Result: %.2f", result)
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")
    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))


from mm_agents.os_symphony.utils.common_utils import draw_coordinates
from mm_agents.os_symphony.utils.process_context import set_current_result_dir


logger = logging.getLogger("desktopenv.experiment")

def run_single_example_os_symphony(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    set_current_result_dir(example_result_dir)
    
    agent.reset(result_dir=example_result_dir)
    env.reset(task_config=example)
    time.sleep(30) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation
    done = False
    step_idx = 0
    # env.controller.start_recording()
    start_time = time.time()

    while not done and step_idx < max_steps:
        response, actions = agent.predict(
            instruction,
            obs,
            step_idx == max_steps - 1
        )
        for action in actions:
            # Save screenshot and trajectory information
            if "reflection" in response and response["reflection"].get("is_milestone"):
                img_name = f"step_{step_idx + 1}_milestone.png"
            else:
                img_name = f"step_{step_idx + 1}.png"
                
            with open(os.path.join(example_result_dir, img_name),
                      "wb") as _f:
                _f.write(obs['screenshot'])
            if "coordinates" in response and response["coordinates"]:
                draw_coordinates(
                    image_bytes=obs['screenshot'], 
                    coordinates=response["coordinates"], 
                    save_path=os.path.join(example_result_dir, img_name[:-4] + "_draw.png")
                )

            logger.info("Step %d: %s", step_idx + 1, action)
            obs, reward, done, info = env.step(action, args.sleep_after_execution)
            logger.info("Done: %s", done)

            with open(os.path.join(example_result_dir, "traj.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "instruction": instruction,
                    "step_num": step_idx + 1,
                    "action": action,
                    "response": response,
                    "done": done,
                    "info": info,
                    "screenshot_file": img_name
                }))
                f.write("\n")
            with open(os.path.join(example_result_dir, f"traj_{step_idx+1}.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "step_num": step_idx + 1,
                    "action": action,
                    "response": response,
                    "done": done,
                    "info": info,
                    "screenshot_file": img_name
                }, f, indent=4, ensure_ascii=False)
            if done:
                logger.info("The episode is done.")
                time.sleep(60)
                break
        step_idx += 1
    end_time = time.time()
    result = float(env.evaluate())
    logger.info("Result: %.2f", result)
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")

    with open(os.path.join(example_result_dir, "time.txt"), "w", encoding="utf-8") as f:
        f.write(f"{end_time-start_time:.2f}\n")


def run_single_example_evocua(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    """
    Unified run function for EvoCUAAgent (supporting both S1 and S2 modes).
    """
    runtime_logger = setup_logger(example, example_result_dir)
    
    # Reset Environment
    env.reset(task_config=example)
    
    # Reset Agent
    # Handle agent reset signature differences if any
    try:
        agent.reset(runtime_logger, vm_ip=env.vm_ip)
    except Exception:
        try:
            agent.reset(runtime_logger)
        except Exception:
            agent.reset()

    time.sleep(60) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation
    done = False
    step_idx = 0

    env.controller.start_recording()
    while not done and step_idx < max_steps:
        # EvoCUAAgent.predict unified signature: returns (response, actions)
        # It handles both modes internally.
        predict_res = agent.predict(instruction, obs)
        
        # Check return signature logic
        if len(predict_res) == 3:
            # Compatibility with S1 original signature if agent was updated to match
            response, actions, info_dict = predict_res
        else:
            response, actions = predict_res
            info_dict = {}

        logger.info(f"Step {step_idx + 1} Actions: {actions}")
        
        # Break if no actions (fail-safe)
        if not actions or (len(actions) == 1 and (actions[0] == "" or "error" in actions[0].lower())):
             # Allow "FAIL" or "DONE" to process through execution loop if agent outputs them as actions
             if not (actions and actions[0] in ["FAIL", "DONE"]):
                 logger.warning("No valid actions returned. Breaking loop.")
                 break

        for action in actions:
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S%f")
            logger.info("Executing action: %s", action)
            
            # Execute
            obs, reward, done, info = env.step(action, args.sleep_after_execution)
            
            logger.info("Reward: %.2f", reward)
            logger.info("Done: %s", done)
            
            # Save screenshot
            screenshot_file = f"step_{step_idx + 1}_{action_timestamp}.png"
            with open(os.path.join(example_result_dir, screenshot_file), "wb") as _f:
                _f.write(obs['screenshot'])
            
            # Log Trajectory
            log_entry = {
                "step_num": step_idx + 1,
                "action_timestamp": action_timestamp,
                "action": action,
                "response": response,
                "reward": reward,
                "done": done,
                "info": info,
                "screenshot_file": screenshot_file
            }
            # Add natural language info if available (S1 style)
            if info_dict:
                log_entry["natural_language_action"] = info_dict.get("action")
            
            with open(os.path.join(example_result_dir, "traj.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(log_entry, ensure_ascii=False))
                f.write("\n")
                
            if done:
                logger.info("The episode is done.")
                break
        
        step_idx += 1
        
    time.sleep(20) # Wait for environment to settle
    result = env.evaluate()
    logger.info("Result: %.2f", result)
    scores.append(result)
    
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")
    
    log_task_completion(example, result, example_result_dir, args)

    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))


def run_single_example_mobileagent_v3(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    """
    Specialized run function for MobileAgent V3.
    
    This agent has a different interface where it calls agent.step() directly
    which internally handles prediction and execution.
    """
    runtime_logger = setup_logger(example, example_result_dir)
    try:
        agent.reset(runtime_logger)
    except:
        agent.reset()
    env.reset(task_config=example)
    time.sleep(60) # Wait for the environment to be ready
    obs = env._get_obs() # Get the initial observation

    done = False
    step_idx = 0
    
    # save the first step
    action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
    with open(os.path.join(example_result_dir, f"step_{step_idx}_{action_timestamp}.png"), "wb") as _f:
        _f.write(obs['screenshot'])
    
    eval_flag = True
    env.controller.start_recording()
    while not done and step_idx < max_steps:
        global_state, action_code, step_status, reward, done = agent.step(instruction, env, args)
        action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")

        if step_status is False:
            eval_flag = False
            done = True
            reward = None
        else:
            obs = env._get_obs()
            with open(os.path.join(example_result_dir, f"step_{step_idx + 1}_{action_timestamp}.png"),
                        "wb") as _f:
                _f.write(obs['screenshot'])
        with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
            f.write(json.dumps({
                "step_num": step_idx + 1,
                "step_status": step_status,
                "action_timestamp": action_timestamp,
                "action": action_code,
                "reward": reward,
                "done": done,
                "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png",
            }))
            f.write("\n")
        if done:    
            logger.info("The episode is done.")
            break
        step_idx += 1

    if eval_flag:
        result = env.evaluate()
        logger.info("Result: %.2f", result)
        scores.append(result)
        with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
            f.write(f"{result}\n")
    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))


def run_single_example_vlaa_gui(agent, env, example, max_steps, instruction, args, example_result_dir, scores, verifier_agent=None):
    def _create_task_runtime_handler(example_result_dir):
        file_handler = logging.FileHandler(
            os.path.join(example_result_dir, "runtime.log"), encoding="utf-8"
        )
        file_handler.setLevel(logging.DEBUG)
        formatter = logging.Formatter(
            fmt="[%(asctime)s %(levelname)s %(module)s/%(lineno)d-%(processName)s] %(message)s"
        )
        file_handler.setFormatter(formatter)
        return file_handler


    def _attach_task_runtime_handler(file_handler, logger_names):
        attached_loggers = []
        for logger_name in logger_names:
            task_logger = logging.getLogger(logger_name)
            task_logger.addHandler(file_handler)
            attached_loggers.append(task_logger)
        return attached_loggers
    
    runtime_file_handler = _create_task_runtime_handler(example_result_dir)
    attached_loggers = _attach_task_runtime_handler(
        runtime_file_handler,
        [
            "desktopenv.experiment",
            "desktopenv.agent",
            "desktopenv.searcher_agent",
            "desktopenv.gemini_rotation",
        ],
    )
    try:
        agent.reset()
        env.reset(task_config=example)

        time.sleep(60)  # Wait for the environment to be ready
        obs = env._get_obs()  # Get the initial observation

        with open(os.path.join(example_result_dir, "step_0.png"), "wb") as _f:
            _f.write(obs["screenshot"])

        with open(
            os.path.join(example_result_dir, "instruction.txt"), "w", encoding="utf-8"
        ) as f:
            f.write(instruction)

        done = False
        step_idx = 0
        verifier_rejection_count = 0
        MAX_VERIFIER_REJECTIONS = 3
        traj_lines = [f"Task: {instruction}"]
        env.controller.start_recording()

        while not done and step_idx < max_steps:
            if step_idx == max_steps - 1:
                obs["is_last_step"] = True
            response, actions = agent.predict(instruction, obs)

            if not actions:
                logger.warning(
                    "Step %d: agent returned an empty action list", step_idx + 1
                )
                traj_lines.append(
                    f"Step {step_idx + 1}: EMPTY_ACTIONS (agent returned no actions)"
                )
                step_idx += 1
                continue

            first_action = str(actions[0]).strip()
            first_action_lower = first_action.lower()

            is_done = first_action_lower == "done"
            is_fail = first_action_lower == "fail"

            if is_done:
                if verifier_agent:
                    verdict = verifier_agent.verify_completion(
                        instruction=instruction,
                        observation=obs,
                        trajectory="\n".join(traj_lines),
                        executor_plan=response.get("executor_plan"),
                    )
                    if verdict.get("complete"):
                        logger.info("Verifier accepted completion.")
                        verifier_rejection_count = 0
                        env.step("DONE", args.sleep_after_execution)
                        break

                    verifier_rejection_count += 1
                    reason = verdict.get("reason", "")
                    missing = verdict.get("missing_steps", "")
                    logger.warning(
                        "Verifier rejected completion (%d/%d): %s | Missing: %s",
                        verifier_rejection_count,
                        MAX_VERIFIER_REJECTIONS,
                        reason,
                        missing,
                    )
                    traj_lines.append(
                        f"Verifier rejected DONE: reason={reason}, missing_steps={missing}"
                    )

                    if verifier_rejection_count >= MAX_VERIFIER_REJECTIONS:
                        _infeasibility_kws = (
                            "infeasible",
                            "not possible",
                            "impossible",
                            "cannot be completed",
                            "does not exist",
                            "not supported",
                            "call fail",
                            "bypassed",
                        )
                        _all_rejections = " ".join(
                            line for line in traj_lines if "Verifier rejected" in line
                        ).lower()
                        _recent_reasons = reason.lower() + " " + missing.lower()
                        _combined = _all_rejections + " " + _recent_reasons
                        if any(kw in _combined for kw in _infeasibility_kws):
                            logger.warning(
                                "Verifier rejected %d times with infeasibility signals - emitting FAIL.",
                                verifier_rejection_count,
                            )
                            traj_lines.append(
                                f"Step {step_idx + 1}: FAIL (verifier detected infeasibility after {verifier_rejection_count} rejections)"
                            )
                            env.step("FAIL", args.sleep_after_execution)
                        else:
                            logger.warning(
                                "Verifier rejected %d times consecutively - accepting DONE to avoid infinite loop.",
                                verifier_rejection_count,
                            )
                            env.step("DONE", args.sleep_after_execution)
                        break

                    agent.restart_after_failed_verification(
                        reason=reason,
                        missing_steps=missing,
                    )
                    step_idx += 1
                    continue
                else:
                    env.step("DONE", args.sleep_after_execution)
                    break

            if is_fail:
                logger.info("Agent reported FAIL at step %d", step_idx + 1)
                traj_lines.append(f"Step {step_idx + 1}: FAIL")
                env.step("FAIL", args.sleep_after_execution)
                break

            if first_action_lower == "next":
                step_idx += 1
                continue

            if first_action_lower == "wait":
                time.sleep(5)
                step_idx += 1
                continue

            verifier_rejection_count = 0
            for action in actions:
                action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
                logger.info("Step %d: %s", step_idx + 1, action)
                traj_lines.append(f"Step {step_idx + 1}: {action}")
                obs, reward, done, info = env.step(action, args.sleep_after_execution)

                logger.info("Reward: %.2f", reward)
                logger.info("Done: %s", done)
                info_str = str(info)
                info_str = (
                    info_str if len(info_str) <= 500 else info_str[:500] + "..."
                )
                traj_lines.append(
                    f"Result: reward={reward:.2f}, done={done}, info={info_str}"
                )
                # Save screenshot and trajectory information
                with open(
                    os.path.join(
                        example_result_dir,
                        f"step_{step_idx + 1}_{action_timestamp}.png",
                    ),
                    "wb",
                ) as _f:
                    _f.write(obs["screenshot"])

                response.update(
                    {
                        "step_num": step_idx + 1,
                        "action_timestamp": action_timestamp,
                        "action": action,
                        "reward": reward,
                        "done": done,
                        "info": info,
                        "screenshot_file": f"step_{step_idx + 1}_{action_timestamp}.png",
                    }
                )
                with open(
                    os.path.join(example_result_dir, "traj.jsonl"),
                    "a",
                    encoding="utf-8",
                ) as f:
                    f.write(json.dumps(response, ensure_ascii=False))
                    f.write("\n")
                if done:
                    logger.info("The episode is done.")
                    break
            step_idx += 1

        time.sleep(20)
        result = env.evaluate()
        logger.info("Result: %.2f", result)
        scores.append(result)
        with open(
            os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8"
        ) as f:
            f.write(f"{result}\n")

        log_task_completion(example, result, example_result_dir, args)
        env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))
    finally:
        for attached_logger in attached_loggers:
            attached_logger.removeHandler(runtime_file_handler)
        runtime_file_handler.close()


def setup_eval_logger(example, example_result_dir):
    runtime_logger = logging.getLogger(f"desktopenv.example.eval.{example['id']}")
    runtime_logger.setLevel(logging.DEBUG)
    runtime_logger.addHandler(logging.FileHandler(os.path.join(example_result_dir, "eval.log")))
    runtime_logger.propagate = False
    return runtime_logger

def run_single_example_pointer(agent, env, example, max_steps, instruction, args, example_result_dir, scores):
    runtime_logger = setup_logger(example, example_result_dir)
    eval_logger = setup_eval_logger(example, example_result_dir)

    # Reset environment first to get fresh VM IP
    env.reset(task_config=example)
    agent.reset(instruction, runtime_logger, example_result_dir)
    
    time.sleep(60)
    obs = env._get_obs()
    done = False
    step_idx = 0
    # env.controller.start_recording()
    while not done and step_idx < max_steps:
        response, actions = agent.predict(obs)
        for action in actions:
            # Capture the timestamp before executing the action
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S%f")
            logger.info("Step %d / %d", step_idx + 1, max_steps)
            obs, reward, done, info = env.step(action, args.sleep_after_execution)

            logger.info("Done: %s", done)
            
            # Save trajectory information
            with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
                f.write(json.dumps({
                    "step_num": step_idx + 1,
                    "action_timestamp": action_timestamp,
                    "action": action,
                    "response": response,
                    "done": done,
                    "info": info,
                }))
                f.write("\n")
            if done:
                logger.info("The episode is done.")
                break
        step_idx += 1
    time.sleep(20) # Wait for the environment to settle
    result = env.evaluate(eval_logger)
    logger.info("Result: %.2f", result)
    agent.log_usage()
    scores.append(result)
    with open(os.path.join(example_result_dir, "result.txt"), "w", encoding="utf-8") as f:
        f.write(f"{result}\n")
    
    # Log task completion to results.json
    log_task_completion(example, result, example_result_dir, args)
    
    # env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))
