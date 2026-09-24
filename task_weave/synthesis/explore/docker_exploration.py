"""Docker container lifecycle management for parallel file-based exploration."""

from __future__ import annotations

import time
import re
import fcntl
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

from loguru import logger
from rich.console import Console

from task_weave.synthesis.capture import _allocate_ports, _remove_container, _start_container, _wait_vm_ready
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.runners.run import _save_stage


def _cleanup_stale_explore_containers(prefix: str = "file_based_explore_") -> None:
    """Best-effort cleanup for stale explore containers from previous failed waves."""
    try:
        import docker  # lazy import

        client = docker.from_env()
        for container in client.containers.list(all=True):
            name = container.name or ""
            if name.startswith(prefix):
                try:
                    container.remove(force=True)
                    logger.info(f"[file_based_exploration] removed stale container '{name}'")
                except Exception as exc:
                    logger.warning(f"[file_based_exploration] failed to remove stale container '{name}': {exc}")
    except Exception as exc:
        logger.warning(f"[file_based_exploration] stale container cleanup skipped: {exc}")


def _explore_container_prefix(log_dir: str) -> str:
    """Build a per-run container prefix so concurrent app syntheses do not collide."""
    path = Path(log_dir)
    raw_name = f"{path.parent.name}_{path.name}" if path.parent.name else path.name
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw_name).strip("_")
    if not name:
        name = "run"
    return f"file_based_explore_{name[:48]}_"


def _container_diagnostic(container: Any, *, server_port: int, vnc_port: int, cdp_port: int, web_port: int) -> dict[str, Any]:
    info: dict[str, Any] = {
        "name": getattr(container, "name", ""),
        "server_port": server_port,
        "vnc_port": vnc_port,
        "cdp_port": cdp_port,
        "web_port": web_port,
    }
    if container is None:
        info["missing"] = True
        return info
    try:
        container.reload()
        info["status"] = getattr(container, "status", "")
        attrs = getattr(container, "attrs", {}) or {}
        state = attrs.get("State", {}) or {}
        info["state"] = {
            "status": state.get("Status", ""),
            "running": state.get("Running"),
            "exit_code": state.get("ExitCode"),
            "oom_killed": state.get("OOMKilled"),
            "error": state.get("Error", ""),
            "started_at": state.get("StartedAt", ""),
            "finished_at": state.get("FinishedAt", ""),
        }
        ports = ((attrs.get("NetworkSettings", {}) or {}).get("Ports", {}) or {})
        info["ports"] = ports
        try:
            logs = container.logs(tail=80).decode("utf-8", errors="replace")
        except Exception as exc:
            logs = f"<failed to read logs: {exc}>"
        info["logs_tail"] = logs
    except Exception as exc:
        info["inspect_error"] = str(exc)
    return info


def _run_parallel_docker_explorations(
    *,
    qcow2_path: str,
    jobs: list[dict[str, Any]],
    app_description: str,
    model_name: str,
    api_key: str,
    base_url: str | None,
    num_screenshots: int,
    window_size: int,
    window_stride: int | None = None,
    score_threshold: float,
    log_dir: str,
    temperature: float,
    max_tokens: int,
    max_parallel_jobs: int | None = None,
    startup_retries: int = 2,
    vm_ready_timeout: int = 420,
    adapter: AppAdapter | None = None,
) -> list[dict[str, Any]]:
    total = len(jobs)
    if total == 0:
        return []
    parallel_limit = max(1, min(max_parallel_jobs or total, total))
    all_results: list[dict[str, Any]] = []
    num_waves = (total + parallel_limit - 1) // parallel_limit
    container_prefix = _explore_container_prefix(log_dir)

    for wave_start in range(0, total, parallel_limit):
        wave_num = wave_start // parallel_limit + 1
        batch = jobs[wave_start: wave_start + parallel_limit]
        count = len(batch)
        logger.info(f"[docker] Wave {wave_num}/{num_waves}: starting {count} containers (jobs {wave_start+1}-{wave_start+count}/{total})")
        wave_dir = Path(log_dir) / "_wave_diagnostics"
        wave_dir.mkdir(parents=True, exist_ok=True)
        ready = False
        last_error = ""
        containers: list[Any] = [None] * count
        server_ports: list[int] = []
        vnc_ports: list[int] = []
        cdp_ports: list[int] = []
        web_ports: list[int] = []

        for attempt in range(1, startup_retries + 1):
            try:
                with open("/tmp/file_based_explore_start.lock", "w", encoding="utf-8") as lock_file:
                    fcntl.flock(lock_file, fcntl.LOCK_EX)
                    _cleanup_stale_explore_containers(container_prefix)
                    server_ports = _allocate_ports(5000, count)
                    vnc_ports = _allocate_ports(8006, count)
                    cdp_ports = _allocate_ports(9222, count)
                    web_ports = _allocate_ports(8080, count)
                    containers = [None] * count

                    # Start containers sequentially with stagger to avoid port/resource races.
                    for i in range(count):
                        containers[i] = _start_container(
                            qcow2_path,
                            f"{container_prefix}{wave_start + i}_{datetime.now().strftime('%H%M%S')}",
                            server_ports[i],
                            vnc_ports[i],
                            cdp_ports[i],
                            web_ports[i],
                        )
                        if i < count - 1:
                            time.sleep(5)

                readiness: list[dict[str, Any]] = []
                with ThreadPoolExecutor(max_workers=count) as pool:
                    wait_futures = {pool.submit(_wait_vm_ready, server_ports[i], vm_ready_timeout): i for i in range(count)}
                    for fut in as_completed(wait_futures):
                        idx = wait_futures[fut]
                        ok = bool(fut.result())
                        readiness.append({
                            "job_index": wave_start + idx,
                            "seed_id": batch[idx]["seed"].seed_id,
                            "goal_name": batch[idx]["goal_name"],
                            "server_port": server_ports[idx],
                            "ready": ok,
                        })
                        if not ok:
                            raise RuntimeError(f"Explore VM {idx} failed to become ready on port {server_ports[idx]}")

                _save_stage(
                    wave_dir,
                    f"wave_{wave_start:02d}_attempt_{attempt:02d}.json",
                    {
                        "wave_start": wave_start,
                        "attempt": attempt,
                        "count": count,
                        "status": "ready",
                        "jobs": [
                            {"seed_id": job["seed"].seed_id, "goal_name": job["goal_name"]}
                            for job in batch
                        ],
                        "readiness": readiness,
                    },
                )
                ready = True
                logger.info(f"[docker] Wave {wave_num}/{num_waves}: all {count} VMs ready (attempt {attempt})")
                break
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                diagnostics = [
                    _container_diagnostic(
                        containers[i],
                        server_port=server_ports[i] if i < len(server_ports) else -1,
                        vnc_port=vnc_ports[i] if i < len(vnc_ports) else -1,
                        cdp_port=cdp_ports[i] if i < len(cdp_ports) else -1,
                        web_port=web_ports[i] if i < len(web_ports) else -1,
                    )
                    for i in range(count)
                ]
                _save_stage(
                    wave_dir,
                    f"wave_{wave_start:02d}_attempt_{attempt:02d}.json",
                    {
                        "wave_start": wave_start,
                        "attempt": attempt,
                        "count": count,
                        "status": "failed_before_explore",
                        "error": last_error,
                        "jobs": [
                            {"seed_id": job["seed"].seed_id, "goal_name": job["goal_name"]}
                            for job in batch
                        ],
                        "container_diagnostics": diagnostics,
                    },
                )
                logger.warning(f"[file_based_exploration] wave {wave_start} startup attempt {attempt} failed: {last_error}")
                for c in containers:
                    if c is not None:
                        _remove_container(c)
                time.sleep(3)
                continue

        if not ready:
            raise RuntimeError(
                f"Explore wave starting at job {wave_start} failed after {startup_retries} startup attempt(s): {last_error}"
            )

        try:
            def _one(i: int) -> dict[str, Any]:
                from task_weave.synthesis.multi_seed import _failed_exploration_result, run_file_based_exploration

                job = batch[i]
                job_log_dir = str(Path(log_dir) / f"{job['seed'].seed_id}_{job['goal_name']}")
                try:
                    return run_file_based_exploration(
                        seed=job["seed"],
                        goal_name=job["goal_name"],
                        goal_prompt=job["goal_prompt"],
                        app_description=app_description,
                        model_name=model_name,
                        api_key=api_key,
                        base_url=base_url,
                        vm_ip="localhost",
                        server_port=server_ports[i],
                        num_screenshots=num_screenshots,
                        window_size=window_size,
                        window_stride=window_stride,
                        score_threshold=score_threshold,
                        log_dir=job_log_dir,
                        console=Console(),
                        temperature=temperature,
                        max_tokens=max_tokens,
                        adapter=adapter,
                    )
                except Exception as exc:
                    return _failed_exploration_result(
                        seed=job["seed"],
                        goal_name=job["goal_name"],
                        run_dir=job_log_dir,
                        exc=exc,
                    )

            results: list[dict[str, Any]] = [None] * count  # type: ignore[assignment]
            with ThreadPoolExecutor(max_workers=count) as pool:
                futures = {pool.submit(_one, i): i for i in range(count)}
                for fut in as_completed(futures):
                    idx = futures[fut]
                    results[idx] = fut.result()
            n_ok = sum(1 for r in results if not r.get("stage_error"))
            logger.info(f"[docker] Wave {wave_num}/{num_waves}: exploration done — {n_ok}/{count} succeeded")
            all_results.extend(results)
        finally:
            for c in containers:
                if c is not None:
                    _remove_container(c)
            logger.info(f"[docker] Wave {wave_num}/{num_waves}: containers cleaned up")
            # Give Docker/QEMU a brief moment to release ports and backing resources
            # before the next exploration wave starts.
            time.sleep(2)

    return all_results
