"""Real-agent validation for synthesized file-based tasks."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from rich.console import Console

from desktop_env.desktop_env import DesktopEnv
from task_weave.synthesis.mm_agents.synth_execution_agent import SynthExecutionAgent
from task_weave.synthesis.runners.run_trajectories import _default_client_password, _load_tasks, run_one_attempt
from task_weave.synthesis.infra.managed_vm import start_managed_vm


def _build_setup_probe_task(task: dict[str, Any]) -> dict[str, Any]:
    original_instruction = str(task.get("instruction", "") or "").strip()
    original_guidance = str(task.get("task_guidance", "") or "").strip()
    probe_instruction = (
        "This is a setup probe, not a completion attempt.\n"
        "Check whether the application launched correctly and the expected seed file is visible or imported.\n"
        "Do not try to finish the original task.\n"
        "Use computer.terminate(status=\"failure\") only when the setup itself is not ready, broken, missing, or clearly mismatched.\n"
        "Failure does NOT mean the original task is impossible; it only means the setup needs to be changed.\n"
        "Within 5 steps, you must produce a final verdict in the Action field as a compact JSON object with keys:\n"
        '{"setup_ok": true/false, "issues": [...], "modifications": [...], "verdict": "ok|needs_review|failed"}\n'
        "Then terminate with computer.terminate(status=\"success\") if setup_ok is true, otherwise terminate with status=\"failure\".\n"
        "If the setup looks correct, report it as setup_ok=true.\n"
        "If something is missing or broken, report setup_ok=false and briefly state the setup problem.\n\n"
        f"Original task:\n{original_instruction}"
    )
    probe_guidance = "Only verify setup readiness: app launch, file import/load, visible scene state, and obvious launch errors."
    if original_guidance:
        probe_guidance += f"\nOriginal guidance for context only:\n{original_guidance}"
    probe_task = dict(task)
    probe_task["instruction"] = probe_instruction
    probe_task["task_guidance"] = probe_guidance
    return probe_task


def _probe_task_summary(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": task.get("id", ""),
        "instruction": task.get("instruction", ""),
        "task_guidance": task.get("task_guidance", ""),
        "seed_id": task.get("seed_id", ""),
        "trajectory": task.get("trajectory", ""),
        "related_apps": task.get("related_apps", []),
        "seed_resource": task.get("seed_resource", {}),
        "light_setup_spec": task.get("light_setup_spec", {}),
    }


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _extract_probe_payload(text: str) -> dict[str, Any] | None:
    candidate_texts = [text.strip()]
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S | re.I)
    if fenced:
        candidate_texts.insert(0, fenced.group(1).strip())
    for candidate in candidate_texts:
        if not candidate:
            continue
        try:
            payload = json.loads(candidate)
        except Exception:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _classify_setup_probe(attempt_dir: str | Path) -> tuple[str, str]:
    traj_path = Path(attempt_dir) / "traj.jsonl"
    if not traj_path.exists():
        return "needs_review", "missing_traj"
    try:
        saw_done = False
        saw_fail = False
        last_action = ""
        last_json_action = ""
        last_text = ""
        with traj_path.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                action = str(row.get("action", "") or "")
                natural_action = str(row.get("natural_language_action", "") or "")
                thought = str(row.get("thought", "") or "")
                last_action = action
                last_text = natural_action.strip() or action.strip() or thought.strip() or last_text
                if natural_action.strip():
                    last_json_action = natural_action.strip()
                elif action.strip():
                    last_json_action = action.strip()
                if action == "DONE":
                    saw_done = True
                elif action == "FAIL":
                    saw_fail = True
        probe_payload = None
        for candidate in (last_json_action, last_action, last_text):
            probe_payload = _extract_probe_payload(candidate)
            if isinstance(probe_payload, dict):
                break
        if isinstance(probe_payload, dict):
            setup_ok = probe_payload.get("setup_ok")
            issues = probe_payload.get("issues", [])
            modifications = probe_payload.get("modifications", [])
            verdict = str(probe_payload.get("verdict", "") or "").strip()
            if isinstance(setup_ok, bool):
                if setup_ok:
                    return "ok", f"agent_json_ok issues={issues} modifications={modifications} verdict={verdict}"
                return "failed", f"agent_json_failed issues={issues} modifications={modifications} verdict={verdict}"
        if saw_done and not saw_fail:
            return "ok", "agent_confirmed_setup"
        if saw_fail:
            return "failed", "agent_reported_setup_failure"
        if last_json_action:
            return "needs_review", f"no_setup_json_verdict_last_action={last_json_action}"
        if last_action or last_text:
            return "needs_review", f"no_setup_verdict_last_action={last_text or last_action}"
        return "needs_review", "no_actions_recorded"
    except Exception as exc:
        return "needs_review", f"probe_parse_error:{type(exc).__name__}:{exc}"


def _run_remote_rollout(
    *,
    task_dir: str,
    output_dir: str,
    model_name: str,
    api_key: str,
    base_url: str,
    host: str,
    server_port: int,
    chromium_port: int,
    vnc_port: int,
    web_port: int,
    max_steps: int,
    sleep_after_step: float,
) -> dict[str, Any]:
    os.environ["REMOTE_HOST"] = host
    os.environ["REMOTE_SERVER_PORT"] = str(server_port)
    os.environ["REMOTE_CHROMIUM_PORT"] = str(chromium_port)
    os.environ["REMOTE_VNC_PORT"] = str(vnc_port)
    os.environ["REMOTE_VLC_PORT"] = str(web_port)

    env = DesktopEnv(provider_name="remote", snapshot_name="desktop", headless=True)
    try:
        tasks = _load_tasks(task_dir)
        if not tasks:
            raise RuntimeError(f"No task.json found under {task_dir}")
        task = _build_setup_probe_task(tasks[0])
        task_id = task.get("id", "task_0001")
        attempt_dir = str(Path(output_dir) / task_id / "attempt_0")
        task_dir_path = Path(task_dir)
        task_probe_dir = task_dir_path / "probe"
        attempt_probe_dir = Path(attempt_dir)
        _write_json(task_probe_dir / "probe_task.json", _probe_task_summary(task))
        _write_json(task_probe_dir / "probe_original_task.json", tasks[0])
        _write_json(attempt_probe_dir / "probe_task.json", _probe_task_summary(task))
        _write_json(attempt_probe_dir / "probe_original_task.json", tasks[0])
        agent = SynthExecutionAgent(
            model=model_name,
            api_key=api_key,
            base_url=base_url,
            max_steps=max_steps,
            max_image_history=3,
            thinking=True,
            password=_default_client_password("remote"),
            temperature=1.0,
            max_tokens=4096,
            cli_tools=task.get("cli_tools", []),
        )
        probe_score = run_one_attempt(agent, env, task, attempt_dir, max_steps, sleep_after_step)
        probe_status, probe_reason = _classify_setup_probe(attempt_dir)
        probe_result = {
            "task_id": task_id,
            "task_dir": task_dir,
            "attempt_dir": attempt_dir,
            "score": 1.0 if probe_status == "ok" else 0.0,
            "probe_status": probe_status,
            "probe_reason": probe_reason,
            "probe_rollout_score": probe_score,
        }
        _write_json(task_probe_dir / "probe_result.json", probe_result)
        return {
            **probe_result,
        }
    finally:
        env.close()


def validate_task_dir_with_agent(
    *,
    task_dir: str,
    model_name: str,
    api_key: str,
    base_url: str,
    output_dir: str | None = None,
    max_steps: int = 5,
    sleep_after_step: float = 2.0,
    validation_vm_ip: str | None = None,
    validation_server_port: int = 5000,
    validation_chromium_port: int = 9222,
    validation_vnc_port: int = 8006,
    validation_web_port: int = 8080,
    validation_qcow2_path: str | None = None,
) -> dict[str, Any]:
    if validation_qcow2_path:
        vm = start_managed_vm(validation_qcow2_path, name_prefix="file_based_validator_vm")
        try:
            result = _run_remote_rollout(
                task_dir=task_dir,
                output_dir=output_dir,
                model_name=model_name,
                api_key=api_key,
                base_url=base_url,
                host="localhost",
                server_port=vm.server_port,
                chromium_port=vm.chromium_port,
                vnc_port=vm.vnc_port,
                web_port=vm.web_port,
                max_steps=max_steps,
                sleep_after_step=sleep_after_step,
            )
            result["validation_mode"] = "managed_qcow2"
            return result
        finally:
            vm.stop()

    if not validation_vm_ip:
        raise ValueError("validation_vm_ip or validation_qcow2_path is required for agent validation")

    effective_output_dir = output_dir or str(Path(task_dir) / "probe")
    result = _run_remote_rollout(
        task_dir=task_dir,
        output_dir=effective_output_dir,
        model_name=model_name,
        api_key=api_key,
        base_url=base_url,
        host=validation_vm_ip,
        server_port=validation_server_port,
        chromium_port=validation_chromium_port,
        vnc_port=validation_vnc_port,
        web_port=validation_web_port,
        max_steps=max_steps,
        sleep_after_step=sleep_after_step,
    )
    result["validation_mode"] = "remote_vm"
    return result


def validate_synthesized_tasks_with_agent(
    *,
    synthesized_tasks: list[dict[str, Any]],
    model_name: str,
    api_key: str,
    base_url: str,
    output_dir: str | None = None,
    console: Console | None = None,
    max_steps: int = 5,
    sleep_after_step: float = 2.0,
    validation_vm_ip: str | None = None,
    validation_server_port: int = 5000,
    validation_chromium_port: int = 9222,
    validation_vnc_port: int = 8006,
    validation_web_port: int = 8080,
    validation_qcow2_path: str | None = None,
) -> list[dict[str, Any]]:
    console = console or Console()
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    for item in synthesized_tasks:
        task_dir = item.get("task_dir", "")
        if not task_dir:
            results.append({
                "seed_id": item.get("seed_id", ""),
                "chain_index": item.get("chain_index"),
                "task_dir": task_dir,
                "score": None,
                "skipped": True,
                "reason": "missing_task_dir",
            })
            continue

        console.print(
            f"[dim]Agent validator: seed={item.get('seed_id','')} chain={item.get('chain_index')} task={task_dir}[/dim]"
        )
        try:
            rollout = validate_task_dir_with_agent(
                task_dir=task_dir,
                model_name=model_name,
                api_key=api_key,
                base_url=base_url,
                output_dir=output_dir or str(Path(task_dir) / "probe"),
                max_steps=max_steps,
                sleep_after_step=sleep_after_step,
                validation_vm_ip=validation_vm_ip,
                validation_server_port=validation_server_port,
                validation_chromium_port=validation_chromium_port,
                validation_vnc_port=validation_vnc_port,
                validation_web_port=validation_web_port,
                validation_qcow2_path=validation_qcow2_path,
            )
            results.append({
                "seed_id": item.get("seed_id", ""),
                "chain_index": item.get("chain_index"),
                "task_dir": task_dir,
                "score": rollout.get("score"),
                "attempt_dir": rollout.get("attempt_dir", ""),
                "task_id": rollout.get("task_id", ""),
                "validation_mode": rollout.get("validation_mode", ""),
                "probe_status": rollout.get("probe_status", ""),
                "probe_reason": rollout.get("probe_reason", ""),
                "probe_rollout_score": rollout.get("probe_rollout_score", None),
                "skipped": False,
            })
        except Exception as exc:
            results.append({
                "seed_id": item.get("seed_id", ""),
                "chain_index": item.get("chain_index"),
                "task_dir": task_dir,
                "score": None,
                "attempt_dir": "",
                "task_id": "",
                "validation_mode": "",
                "probe_status": "",
                "probe_reason": "",
                "probe_rollout_score": None,
                "skipped": False,
                "error": f"{type(exc).__name__}: {exc}",
            })

    return results
