#!/usr/bin/env python3
"""run_trajectories.py — Run synthesised tasks with an agent, collect OSWorld trajectories.

Usage
-----
    python synthesis/run_trajectories.py \\
        --tasks_dir   /path/to/synth_tasks/   \\
        --output_dir  /path/to/trajectories/  \\
        --model       kimi-k2.5               \\
        --base_url    https://api.moonshot.ai/v1 \\
        --api_key     sk-...                  \\
        --max_steps   15                      \\
        --n_parallel  3                       \\  # run each task N times in parallel
        --sleep       2.0

Parallel mode (--n_parallel > 1)
---------------------------------
Each task is attempted ``n_parallel`` times simultaneously, each on its own
DesktopEnv instance. All trajectories are saved (pass or fail); the best score
is reported. Use --vm_ips to provide explicit IP:port pairs, one per worker.
If --vm_ips is not given, DesktopEnv auto-allocates VMs (snapshot pool).

Output layout (one sub-dir per attempt):

    <output_dir>/
      <task_id>/
        attempt_0/   traj.jsonl  step_*.png  result.txt  messages.json
        attempt_1/   ...
        attempt_2/   ...
        best_score.txt
"""

from __future__ import annotations

import argparse
import datetime
import json
import logging
import os
import queue as _queue
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_ROOT))

import requests as _req
from loguru import logger
from rich.console import Console
from rich.panel import Panel

from task_weave.synthesis.mm_agents.synth_execution_agent import SynthExecutionAgent

try:
    from desktop_env.desktop_env import DesktopEnv
    _HAS_DESKTOP_ENV = True
except ImportError:
    _HAS_DESKTOP_ENV = False
    logger.warning("desktop_env not found — DesktopEnv unavailable.")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _setup_logger(task_id: str, result_dir: str) -> logging.Logger:
    lg = logging.getLogger(f"synth_traj.{task_id}")
    lg.setLevel(logging.DEBUG)
    os.makedirs(result_dir, exist_ok=True)
    lg.addHandler(logging.FileHandler(os.path.join(result_dir, "runtime.log")))
    return lg


def _load_tasks(tasks_dir: str) -> list[dict]:
    tasks = []
    for p in sorted(Path(tasks_dir).glob("**/*.json")):
        if p.name == "task_package.json":
            continue
        try:
            with open(p, encoding="utf-8") as f:
                t = json.load(f)
            if "instruction" in t or "task" in t:
                t.setdefault("_source_file", str(p))
                if "instruction" not in t and "task" in t:
                    t["instruction"] = t["task"]
                tasks.append(t)
        except Exception as e:
            logger.warning(f"Skipping {p}: {e}")
    return tasks


def _cli_exec(vm_ip: str, server_port: int, command: str) -> dict:
    """Execute a shell command in the VM via /execute endpoint."""
    try:
        resp = _req.post(
            f"http://{vm_ip}:{server_port}/execute",
            json={"command": command, "shell": True},
            timeout=60,
        )
        return resp.json() if resp.status_code == 200 else {"output": "", "error": resp.text, "returncode": -1}
    except Exception as e:
        return {"output": "", "error": str(e), "returncode": -1}


def _get_server_port(env) -> int:
    """Return the VM HTTP server port, tolerating different DesktopEnv attr names."""
    for attr in ("server_port", "vm_server_port", "_server_port"):
        v = getattr(env, attr, None)
        if v is not None:
            return int(v)
    return 5000  # OSWorld default


def _default_client_password(provider: str) -> str:
    """Match DesktopEnv's provider-specific default password behavior."""
    return "osworld-public-evaluation" if provider == "aws" else "password"


def _evaluate_task(env, task: dict, result_dir: str) -> float:
    """Evaluate a completed task attempt.

    Strategy:
      1. If the task dir contains verifier.py (synthesised task), upload it to
         the VM and run it.  The generated verifier uses os.walk / subprocess on
         the VM filesystem, so it must execute *inside* the VM.
      2. Otherwise fall back to env.evaluate() (standard OSWorld tasks).

    Returns a float score in [0, 1].
    """
    # Locate verifier.py — prefer the attempt result_dir, then the source dir
    verifier_path: Path | None = None
    for candidate in [
        Path(result_dir) / "verifier.py",
        Path(task.get("_source_file", "")).parent / "verifier.py",
    ]:
        if candidate.exists():
            verifier_path = candidate
            break

    if verifier_path:
        verifier_code = verifier_path.read_text(encoding="utf-8")
        vm_ip   = getattr(env, "vm_ip", None)
        vm_port = _get_server_port(env)

        if vm_ip:
            # Upload verifier to VM and execute it
            # Wrap: call verify(None) and print the float result
            wrapper = (
                "import sys, os\n"
                + verifier_code
                + "\ntry:\n    print(float(verify(None)))\nexcept Exception as e:\n    print(0.0)\n"
            )
            # Write via /execute (heredoc-style)
            escaped = wrapper.replace("'", "'\\''")
            upload = _cli_exec(vm_ip, vm_port, f"cat > /tmp/_synth_verifier.py << 'PYEOF'\n{wrapper}\nPYEOF")
            if upload.get("returncode", -1) != 0:
                logger.warning("[eval] failed to upload verifier.py to VM, score=0")
                return 0.0
            run = _cli_exec(vm_ip, vm_port, "python3 /tmp/_synth_verifier.py 2>/dev/null")
            try:
                return float(run.get("output", "0").strip())
            except ValueError:
                logger.warning(f"[eval] verifier output not a float: {run.get('output')}")
                return 0.0

    # Standard OSWorld evaluator
    try:
        return float(env.evaluate())
    except Exception as e:
        logger.error(f"[eval] env.evaluate() failed: {e}")
        return 0.0


def _replace_images_with_paths(messages: list[dict], result_dir: str, step_num: int) -> list[dict]:
    """Deep-copy messages, replacing base64 image_url with relative file paths.

    Each image is saved as obs_stepN_imgM.png in result_dir.
    The returned messages use relative paths (just the filename).
    """
    import copy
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
                        # Save image to file
                        img_counter += 1
                        fname = f"obs_step{step_num}_img{img_counter}.png"
                        fpath = os.path.join(result_dir, fname)
                        # Extract base64 data
                        _, b64data = url.split(",", 1)
                        import base64 as _b64
                        with open(fpath, "wb") as imgf:
                            imgf.write(_b64.b64decode(b64data))
                        new_content.append({"type": "image_url", "image_url": {"url": fname}})
                    else:
                        new_content.append(item)
                else:
                    new_content.append(item)
            out.append({"role": msg["role"], "content": new_content})
        else:
            out.append({"role": msg["role"], "content": content or ""})
        # Copy reasoning_content if present
        if "reasoning_content" in msg:
            out[-1]["reasoning_content"] = msg["reasoning_content"]
    return out


# ---------------------------------------------------------------------------
# Single attempt
# ---------------------------------------------------------------------------

def run_one_attempt(
    agent: SynthExecutionAgent,
    env: "DesktopEnv",
    task: dict,
    result_dir: str,
    max_steps: int,
    sleep_after_step: float,
) -> float:
    """Run one attempt of a task. Returns evaluation score.

    Handles both GUI actions (pyautogui) and CLI actions (__CLI__: sentinel),
    mirroring run_single_example_gui_cli in lib_run_single.py.

    SFT output (written after eval so score is known):
      sft_steps.jsonl       — one line per step (step-level samples)
      sft_trajectory.jsonl  — one line, full multi-turn conversation
    """
    os.makedirs(result_dir, exist_ok=True)
    task_id    = task.get("id", "unknown")
    instruction = task.get("instruction", task.get("task", ""))
    task_guidance = task.get("task_guidance") or None

    runtime_logger = _setup_logger(task_id, result_dir)
    agent.reset(runtime_logger)

    env.reset(task_config=task)
    time.sleep(60)

    obs  = env._get_obs()
    done = False
    step_idx = 0
    env.controller.start_recording()

    # SFT accumulator — filled during the loop, score filled after eval
    sft_steps_raw: list[dict] = []   # one entry per step

    while not done and step_idx < max_steps:
        _actions_before = len(agent.actions)

        response, actions, info_dict = agent.predict(
            instruction,
            obs,
            task_guidance=task_guidance,
            step_idx=step_idx + 1,
        )

        # Collect SFT step sample — replace base64 images with relative paths
        sft_messages = _replace_images_with_paths(
            agent.last_messages_raw, result_dir, step_idx + 1
        )
        sft_messages.append({
            "role":             "assistant",
            "content":          response.get("content", "") if isinstance(response, dict) else "",
            "reasoning_content": response.get("reasoning_content", "") if isinstance(response, dict) else "",
        })
        sft_steps_raw.append({
            "id":               f"{task_id}_step_{step_idx + 1}",
            "task_id":          task_id,
            "step_num":         step_idx + 1,
            "score":            None,  # filled after env.evaluate()
            "messages":         sft_messages,
        })

        if agent.last_messages:
            with open(os.path.join(result_dir, "messages.json"), "w", encoding="utf-8") as f:
                json.dump(agent.last_messages, f, ensure_ascii=False, indent=2)

        for action in actions:
            action_timestamp = datetime.datetime.now().strftime("%Y%m%d@%H%M%S%f")
            runtime_logger.info("Step %d: %s", step_idx + 1, action)

            # ── special sentinels — intercept before GUI/CLI ──────────────
            if action == "WAIT":
                time.sleep(3)
                obs = env._get_obs()
                step_idx += 1
                continue
            if action in ("DONE", "FAIL"):
                done = True
                obs = env._get_obs()
                break

            # ── CLI action ────────────────────────────────────────────────
            if isinstance(action, str) and action.startswith("__CLI__:"):
                command = action[len("__CLI__:"):]
                result  = _cli_exec(env.vm_ip, _get_server_port(env), command)
                cli_out = result.get("output", "").strip()
                cli_rc  = result.get("returncode", -1)
                cli_err = result.get("error",  "").strip()

                obs = env._get_obs()
                reward, done, info = 0, False, {
                    "cli_output":    cli_out,
                    "cli_returncode": cli_rc,
                    "cli_error":     cli_err,
                }
                runtime_logger.info("CLI rc=%s output=%s", cli_rc, cli_out[:200])
                if cli_err:
                    runtime_logger.warning("CLI error=%s", cli_err[:100])

            # ── GUI action ────────────────────────────────────────────────
            else:
                obs, reward, done, info = env.step(action, sleep_after_step)
                cli_out  = ""
                cli_rc   = None
                cli_err  = ""

            # Feed CLI result back into agent history
            _agent_self_appended = len(agent.actions) > _actions_before
            if not _agent_self_appended:
                if cli_out or cli_err:
                    result_summary = f"rc={cli_rc}, output={cli_out[:300]}" + (f", error={cli_err[:200]}" if cli_err else "")
                    agent.actions.append(f"{action} → [{result_summary}]")
                else:
                    agent.actions.append(action)
                if hasattr(agent, "observations"):
                    agent.observations.append(obs)
            else:
                if cli_out or cli_err:
                    result_summary = f"rc={cli_rc}, output={cli_out[:300]}" + (f", error={cli_err[:200]}" if cli_err else "")
                    agent.actions.append(f"{action} → [{result_summary}]")
                    if hasattr(agent, "observations"):
                        agent.observations.append(obs)
                    if hasattr(agent, "cots"):
                        agent.cots.append({"thought": "", "action": f"CLI result: rc={cli_rc}", "code": ""})

            runtime_logger.info("reward=%.2f done=%s", reward, done)

            # Save screenshot
            screenshot_file = f"step_{step_idx + 1}_{action_timestamp}.png"
            with open(os.path.join(result_dir, screenshot_file), "wb") as f:
                f.write(obs["screenshot"])

            # Append to traj.jsonl
            with open(os.path.join(result_dir, "traj.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "step_num":               step_idx + 1,
                    "action_timestamp":       action_timestamp,
                    "action":                 action,
                    "natural_language_action": info_dict.get("action", ""),
                    "thought":                info_dict.get("thought", ""),
                    "cli_output":             cli_out,
                    "cli_returncode":         cli_rc,
                    "reward":                 reward,
                    "done":                   done,
                    "info":                   info,
                    "screenshot_file":        screenshot_file,
                }, ensure_ascii=False))
                f.write("\n")

            if done:
                break

        step_idx += 1

    time.sleep(20)
    score = _evaluate_task(env, task, result_dir)
    runtime_logger.info("score=%.2f", score)

    with open(os.path.join(result_dir, "result.txt"), "w") as f:
        f.write(f"{score}\n")

    env.controller.end_recording(os.path.join(result_dir, "recording.mp4"))

    # ── Write SFT data ────────────────────────────────────────────────────────
    _write_sft(sft_steps_raw, score, task_id, result_dir)

    return score


def _write_sft(sft_steps_raw: list[dict], score: float, task_id: str, result_dir: str) -> None:
    """Write step-level and trajectory-level SFT JSONL files.

    Format (each sample):
      id, task_id, step_num (step-level only), score, messages
      messages[-1] is the assistant turn with content + reasoning_content fields.
    """
    if not sft_steps_raw:
        return

    # Fill score into every step
    for s in sft_steps_raw:
        s["score"] = score

    # ── sft_steps.jsonl — one line per step ───────────────────────────────
    with open(os.path.join(result_dir, "sft_steps.jsonl"), "w", encoding="utf-8") as f:
        for s in sft_steps_raw:
            f.write(json.dumps(s, ensure_ascii=False))
            f.write("\n")

    # ── sft_trajectory.jsonl — full multi-turn, one line ─────────────────
    # Each step's last_messages_raw already contains the full compressed
    # history.  To avoid duplication we only take the NEWEST user message
    # from each step (msgs[-2]) plus its assistant response (msgs[-1]).

    first_msgs = sft_steps_raw[0]["messages"]
    system_msg = first_msgs[0] if first_msgs and first_msgs[0]["role"] == "system" else None

    traj_messages: list[dict] = []
    if system_msg:
        traj_messages.append(system_msg)

    for s in sft_steps_raw:
        msgs = s["messages"]
        # msgs[-2] = current user screenshot + instruction text
        # msgs[-1] = assistant response (appended in run_one_attempt)
        if len(msgs) >= 2:
            traj_messages.append(msgs[-2])   # newest user turn
            traj_messages.append(msgs[-1])   # assistant response

    traj_sample = {
        "id":       task_id,
        "task_id":  task_id,
        "score":    score,
        "messages": traj_messages,
    }
    with open(os.path.join(result_dir, "sft_trajectory.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps(traj_sample, ensure_ascii=False))
        f.write("\n")


# ---------------------------------------------------------------------------
# Parallel task runner
# ---------------------------------------------------------------------------

def run_task_parallel(
    task: dict,
    envs: list,
    agent_factory,
    output_dir: str,
    n_parallel: int,
    max_steps: int,
    sleep_after_step: float,
    console: Console,
) -> list[float]:
    """Run the same task n_parallel times, each on its own DesktopEnv.

    Returns list of scores (one per attempt).
    """
    task_id = task.get("id", "task")
    task_dir = os.path.join(output_dir, task_id)
    os.makedirs(task_dir, exist_ok=True)

    def _worker(attempt_idx: int) -> float:
        attempt_dir = os.path.join(task_dir, f"attempt_{attempt_idx}")
        env   = envs[attempt_idx]
        agent = agent_factory()
        try:
            score = run_one_attempt(agent, env, task, attempt_dir, max_steps, sleep_after_step)
        except Exception as e:
            logger.error(f"[attempt {attempt_idx}] crashed: {e}")
            os.makedirs(attempt_dir, exist_ok=True)
            with open(os.path.join(attempt_dir, "result.txt"), "w") as f:
                f.write("0.0\n")
            score = 0.0
        return score

    scores: list[float] = [0.0] * n_parallel
    with ThreadPoolExecutor(max_workers=n_parallel) as pool:
        futures = {pool.submit(_worker, i): i for i in range(n_parallel)}
        for fut in as_completed(futures):
            i = futures[fut]
            scores[i] = fut.result()
            console.print(
                f"  [dim]attempt {i}:[/dim] "
                f"[{'green' if scores[i] > 0 else 'red'}]{scores[i]:.2f}"
            )

    best = max(scores)
    with open(os.path.join(task_dir, "best_score.txt"), "w") as f:
        f.write(f"{best}\n")

    return scores


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--tasks_dir",        required=True)
    p.add_argument("--output_dir",       required=True)
    p.add_argument("--model",            required=True)
    p.add_argument("--base_url",         required=True)
    p.add_argument("--api_key",          default=None)
    p.add_argument("--max_steps",        type=int,   default=15)
    p.add_argument("--n_parallel",       type=int,   default=1,
                   help="Number of parallel attempts per task")
    # DesktopEnv construction — each worker gets its own env instance
    p.add_argument("--provider",         default="vmware",
                   help="VM provider: vmware | virtualbox | docker | aws (default: vmware)")
    p.add_argument("--path_to_vm",       default=None,
                   help="Path to .vmx / .vbox file. Required for vmware/virtualbox. "
                        "For n_parallel>1 with local VMs, supply comma-separated paths: "
                        "path1.vmx,path2.vmx,...")
    p.add_argument("--snapshot_name",    default="desktop",
                   help="Snapshot to revert to before each task (default: desktop)")
    p.add_argument("--sleep",            type=float, default=2.0)
    p.add_argument("--no_thinking",      action="store_true", default=False)
    p.add_argument("--max_image_history", type=int,  default=3)
    p.add_argument("--password",         default="")
    p.add_argument("--temperature",      type=float, default=1.0)
    p.add_argument("--max_tokens",       type=int,   default=4096)
    p.add_argument("--headless",         action="store_true", default=False)
    return p.parse_args()


def main() -> None:
    args = parse_args()
    console = Console()

    if not _HAS_DESKTOP_ENV:
        console.print("[red]Error:[/red] desktop_env not found.")
        sys.exit(1)

    api_key = args.api_key or os.environ.get("KIMI_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not api_key:
        console.print("[red]Error:[/red] api_key not set.")
        sys.exit(1)

    thinking = not args.no_thinking
    effective_password = args.password or _default_client_password(args.provider)

    tasks = _load_tasks(args.tasks_dir)
    if not tasks:
        console.print(f"[yellow]No tasks found in {args.tasks_dir}[/yellow]")
        sys.exit(0)
    console.print(f"[bold]Loaded [green]{len(tasks)}[/green] task(s), "
                  f"[green]{args.n_parallel}[/green] parallel attempt(s) each[/bold]")

    # Agent factory — creates a fresh agent per attempt (no shared state)
    def _agent_factory(cli_tools: list | None = None) -> SynthExecutionAgent:
        return SynthExecutionAgent(
            model=args.model,
            api_key=api_key,
            base_url=args.base_url,
            max_steps=args.max_steps,
            max_image_history=args.max_image_history,
            thinking=thinking,
            password=effective_password,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
            cli_tools=cli_tools or [],
        )

    # Build DesktopEnv instances — one per parallel worker.
    # vm_ip / server_port are NOT constructor params; they are assigned
    # dynamically by _start_emulator() inside env.reset(). We just need
    # separate env instances so each has its own VM.
    vm_paths = [p.strip() for p in (args.path_to_vm or "").split(",") if p.strip()]

    # Warn if fewer VM paths than parallel workers — workers will share VMs
    if vm_paths and len(vm_paths) < args.n_parallel:
        console.print(
            f"[yellow]Warning:[/yellow] only {len(vm_paths)} VM path(s) for "
            f"{args.n_parallel} parallel worker(s). Workers will share VMs — "
            "this may cause snapshot conflicts. Supply one path per worker."
        )

    envs: list = []
    for i in range(args.n_parallel):
        kwargs: dict = {
            "provider_name": args.provider,
            "snapshot_name": args.snapshot_name,
        }
        if args.headless:
            kwargs["headless"] = True
        # For local providers (vmware/virtualbox) supply distinct VM paths.
        # For cloud/docker providers the manager allocates VMs automatically.
        if vm_paths:
            kwargs["path_to_vm"] = vm_paths[i % len(vm_paths)]
        envs.append(DesktopEnv(**kwargs))

    # Run all tasks — global task queue + env pool (each env is one worker)
    all_scores: list[float | None] = [None] * len(tasks)
    output_root = Path(args.output_dir)
    output_root.mkdir(parents=True, exist_ok=True)

    task_queue: _queue.Queue = _queue.Queue()
    for i, task in enumerate(tasks):
        task_queue.put((i, task))

    def _worker(env_idx: int) -> None:
        env = envs[env_idx]
        while True:
            try:
                i, task = task_queue.get_nowait()
            except _queue.Empty:
                break
            task_id = task.get("id", f"task_{i:04d}")
            console.rule(f"[bold blue][env {env_idx}] Task {i + 1}/{len(tasks)} — {task_id}")
            console.print(f"[dim]{task.get('instruction', '')[:100]}[/dim]")
            attempt_dir = str(output_root / task_id / "attempt_0")
            agent = _agent_factory(cli_tools=task.get("cli_tools", []))
            try:
                score = run_one_attempt(agent, env, task, attempt_dir, args.max_steps, args.sleep)
            except Exception as e:
                logger.error(f"[env {env_idx}] task {task_id} crashed: {e}")
                score = 0.0
            all_scores[i] = score
            # Write best_score.txt per task directory
            score_file = output_root / task_id / "best_score.txt"
            score_file.parent.mkdir(parents=True, exist_ok=True)
            score_file.write_text(f"{score:.4f}\n")
            console.print(f"[bold][env {env_idx}] task {task_id} score={score:.2f}[/bold]")

    n_workers = len(envs)
    with ThreadPoolExecutor(max_workers=n_workers) as pool:
        futs = [pool.submit(_worker, ei) for ei in range(n_workers)]
        for fut in as_completed(futs):
            try:
                fut.result()
            except Exception as e:
                logger.error(f"worker crashed: {e}")

    # Fill any None slots (workers that never ran) with 0.0
    final_scores: list[float] = [s if s is not None else 0.0 for s in all_scores]

    n_pass = sum(1 for s in final_scores if s > 0)
    console.print(Panel(
        f"Tasks run    : {len(final_scores)}\n"
        f"Pass (best>0): {n_pass}\n"
        f"Avg best     : {sum(final_scores) / len(final_scores):.3f}\n"
        f"Output       : {args.output_dir}",
        title="[bold green]Trajectory Collection Complete",
        border_style="green",
    ))

    # ── Merge SFT files across all tasks/attempts ─────────────────────────
    _merge_sft(str(output_root), console)


def _merge_sft(output_root: str, console: Console) -> None:
    """Collect all sft_steps.jsonl and sft_trajectory.jsonl from subdirs,
    write merged files at the output root."""
    steps_out = os.path.join(output_root, "sft_steps_all.jsonl")
    traj_out  = os.path.join(output_root, "sft_trajectories_all.jsonl")

    n_steps = 0
    n_trajs = 0

    with open(steps_out, "w", encoding="utf-8") as fs, \
         open(traj_out,  "w", encoding="utf-8") as ft:
        for p in sorted(Path(output_root).rglob("sft_steps.jsonl")):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        fs.write(line + "\n")
                        n_steps += 1
        for p in sorted(Path(output_root).rglob("sft_trajectory.jsonl")):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        ft.write(line + "\n")
                        n_trajs += 1

    console.print(
        f"[cyan]SFT merged → "
        f"{steps_out} ({n_steps} steps), "
        f"{traj_out} ({n_trajs} trajectories)[/cyan]"
    )


if __name__ == "__main__":
    main()
