"""Parallel setup verification — runs N Docker VMs concurrently."""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from threading import Lock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent))

from loguru import logger
from rich.console import Console

from task_weave.synthesis.adapters import get_adapter
from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.capture import _allocate_ports, _remove_container, _start_container, _wait_vm_ready
from task_weave.synthesis.seed_manifest import SeedRecord, load_seed_manifest
from task_weave.synthesis.synthesize.setup_verifier import run_setup_review, verify_static

# Thread-safe port allocation with reservation tracking
_port_lock = Lock()
_reserved_ports: set[int] = set()  # ports claimed but not yet bound by Docker
_boot_counter = 0  # stagger QEMU boots


def verify_one_task(
    task_file: Path,
    seed: SeedRecord,
    qcow2_path: str,
    model_name: str,
    api_key: str,
    base_url: str,
    max_steps: int,
    vm_ready_timeout: int,
    adapter=None,  # Optional[AppAdapter]
) -> dict:
    """Verify a single task in its own Docker VM. Thread-safe."""
    pkg = json.loads(task_file.read_text(encoding="utf-8"))
    seed_id = pkg.get("seed_id", "")
    chain_name = task_file.parent.name

    # Stage A: static
    static_result = verify_static(pkg)
    if static_result.static_errors:
        return {
            "task_file": str(task_file),
            "seed_id": seed_id,
            "chain": chain_name,
            **static_result.to_dict(),
        }

    # Stage B+C: VM review — allocate all ports under lock with reservation
    with _port_lock:
        ports = _allocate_ports(5000, 1)
        while ports[0] in _reserved_ports:
            ports = _allocate_ports(ports[0] + 1, 1)
        vnc_ports = _allocate_ports(8006, 1)
        while vnc_ports[0] in _reserved_ports:
            vnc_ports = _allocate_ports(vnc_ports[0] + 1, 1)
        cdp_ports = _allocate_ports(9222, 1)
        while cdp_ports[0] in _reserved_ports:
            cdp_ports = _allocate_ports(cdp_ports[0] + 1, 1)
        web_ports = _allocate_ports(8080, 1)
        while web_ports[0] in _reserved_ports:
            web_ports = _allocate_ports(web_ports[0] + 1, 1)
        claimed = {ports[0], vnc_ports[0], cdp_ports[0], web_ports[0]}
        _reserved_ports.update(claimed)
    container = None

    try:
        # Stagger only the initial burst of QEMU boots to avoid IO contention
        global _boot_counter
        with _port_lock:
            my_index = _boot_counter
            _boot_counter += 1
        # Only stagger the first N boots (where N = parallel workers);
        # subsequent tasks start after a prior container is freed, no stagger needed.
        if my_index < 10:
            stagger = my_index * 15
            if stagger > 0:
                logger.info(f"[verify] stagger wait {stagger}s before starting container for {seed_id}/{chain_name}")
                time.sleep(stagger)

        container_name = f"verify_{seed_id}_{chain_name}_{datetime.now().strftime('%H%M%S%f')}"
        container = _start_container(
            qcow2_path, container_name,
            ports[0], vnc_ports[0], cdp_ports[0], web_ports[0],
        )
        if not _wait_vm_ready(ports[0], vm_ready_timeout):
            raise RuntimeError(f"VM not ready on port {ports[0]} after {vm_ready_timeout}s")

        vm = VMHandle(vm_ip="localhost", server_port=ports[0])
        console = Console(quiet=True)  # per-thread console

        review_result = run_setup_review(
            task_package=pkg,
            seed=seed,
            vm=vm,
            model_name=model_name,
            api_key=api_key,
            base_url=base_url,
            max_steps=max_steps,
            task_dir=task_file.parent,
            console=console,
            adapter=adapter,
        )

        # Apply revision if needed
        if review_result.revised_instruction:
            original_instruction = pkg.get("instruction", "")
            original_guidance = pkg.get("task_guidance", "")
            if "original_instruction" not in pkg:
                pkg["original_instruction"] = original_instruction
            if "original_task_guidance" not in pkg:
                pkg["original_task_guidance"] = original_guidance
            pkg["instruction"] = review_result.revised_instruction
            if review_result.revised_task_guidance:
                pkg["task_guidance"] = review_result.revised_task_guidance
            task_file.write_text(json.dumps(pkg, ensure_ascii=False, indent=2), encoding="utf-8")

            review_dict = review_result.to_dict()
            review_dict["original_instruction"] = original_instruction
            review_dict["original_task_guidance"] = original_guidance
        else:
            review_dict = review_result.to_dict()

        return {
            "task_file": str(task_file),
            "seed_id": seed_id,
            "chain": chain_name,
            **review_dict,
        }

    except Exception as exc:
        tb = traceback.format_exc()
        logger.warning(f"[verify] {seed_id}/{chain_name} error: {exc}\n{tb}")
        return {
            "task_file": str(task_file),
            "seed_id": seed_id,
            "chain": chain_name,
            "status": "error",
            "error": str(exc),
        }
    finally:
        if container is not None:
            _remove_container(container)
        with _port_lock:
            _reserved_ports.difference_update(claimed)


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Parallel setup verification")
    parser.add_argument("--config", default="", help="YAML config file")
    parser.add_argument("--task-dir", default="", help="Root directory containing task packages")
    parser.add_argument("--setup-manifest", default="", help="Setup seeds manifest JSON")
    parser.add_argument("--qcow2-path", default="", help="qcow2 path for Docker VMs")
    parser.add_argument("--model-name", default="kimi-k2-5")
    parser.add_argument("--base-url", default="https://dashscope.aliyuncs.com/compatible-mode/v1")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--log-dir", default="", help="Directory for verification logs")
    parser.add_argument("--vm-ready-timeout", type=int, default=420)
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--parallel", type=int, default=6, help="Number of parallel Docker VMs")
    args = parser.parse_args()

    # Load config if provided
    if args.config:
        import yaml
        with open(args.config, encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        task_dir_str = cfg.get("task_dir", "") or args.task_dir
        setup_manifest_str = cfg.get("setup_manifest", "") or args.setup_manifest
        qcow2_path = cfg.get("qcow2_path", "") or args.qcow2_path
        model_name = cfg.get("model_name", "") or args.model_name
        base_url = cfg.get("base_url", "") or args.base_url
        api_key_cfg = cfg.get("api_key", "") or args.api_key
        log_dir_str = cfg.get("log_dir", "") or args.log_dir
        vm_ready_timeout = int(cfg.get("vm_ready_timeout", args.vm_ready_timeout))
        max_steps = int(cfg.get("max_steps", args.max_steps))
        parallel = int(cfg.get("parallel", args.parallel))
    else:
        task_dir_str = args.task_dir
        setup_manifest_str = args.setup_manifest
        qcow2_path = args.qcow2_path
        model_name = args.model_name
        base_url = args.base_url
        api_key_cfg = args.api_key
        log_dir_str = args.log_dir
        vm_ready_timeout = args.vm_ready_timeout
        max_steps = args.max_steps
        parallel = args.parallel

    if not task_dir_str or not setup_manifest_str or not qcow2_path:
        raise SystemExit("--task-dir, --setup-manifest, and --qcow2-path are required")

    api_key = api_key_cfg or os.environ.get("KIMI_API_KEY") or os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        raise SystemExit("API key required (--api-key, config, or KIMI_API_KEY env)")

    console = Console()
    task_root = Path(task_dir_str)
    setup_seeds = load_seed_manifest(setup_manifest_str)
    seed_by_id = {s.seed_id: s for s in setup_seeds}

    # Find all task_package.json files
    # Use glob.glob to follow symlinks (Path.rglob doesn't)
    import glob as _glob
    task_files = sorted(
        Path(p) for p in _glob.glob(str(task_root / "**" / "task_package.json"), recursive=True)
    )
    console.print(f"Found {len(task_files)} task packages in {task_root}")
    console.print(f"Running with {parallel} parallel Docker VMs")

    log_dir = Path(log_dir_str) if log_dir_str else task_root / "_verification_logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    log_path = log_dir / "verification.log"
    logger.add(str(log_path), level="INFO", format="{time:YYYY-MM-DD HH:mm:ss} | {level:<7} | {message}")
    logger.info(f"Starting parallel verification of {len(task_files)} tasks with {parallel} workers")

    # Filter tasks that have a valid seed
    work_items = []
    skipped = []
    for task_file in task_files:
        pkg = json.loads(task_file.read_text(encoding="utf-8"))
        seed_id = pkg.get("seed_id", "")
        seed = seed_by_id.get(seed_id)
        if not seed:
            skipped.append({
                "task_file": str(task_file),
                "seed_id": seed_id,
                "chain": task_file.parent.name,
                "status": "skipped",
                "reason": "seed_not_in_manifest",
            })
            continue
        # Resolve adapter from related_apps
        related_apps = pkg.get("related_apps", [])
        app_name = related_apps[0] if related_apps else ""
        adapter = None
        if app_name:
            try:
                adapter = get_adapter(app_name)
            except (ValueError, KeyError):
                pass
        work_items.append((task_file, seed, adapter))

    console.print(f"  {len(work_items)} tasks to verify, {len(skipped)} skipped (no seed)")

    results = list(skipped)
    t0 = time.time()
    completed = 0

    with ThreadPoolExecutor(max_workers=parallel) as executor:
        futures = {}
        for task_file, seed, adapter in work_items:
            fut = executor.submit(
                verify_one_task,
                task_file=task_file,
                seed=seed,
                qcow2_path=qcow2_path,
                model_name=model_name,
                api_key=api_key,
                base_url=base_url,
                max_steps=max_steps,
                vm_ready_timeout=vm_ready_timeout,
                adapter=adapter,
            )
            futures[fut] = (task_file, seed)

        for fut in as_completed(futures):
            task_file, seed = futures[fut]
            completed += 1
            try:
                result = fut.result()
                status = result.get("status", "?")
                color = {"pass": "green", "needs_revision": "yellow", "fail": "red", "error": "red"}.get(status, "white")
                console.print(
                    f"[{completed}/{len(work_items)}] "
                    f"[{color}]{status.upper()}[/{color}] "
                    f"{result.get('seed_id', '')}/{result.get('chain', '')}"
                )
                results.append(result)
            except Exception as exc:
                console.print(f"[{completed}/{len(work_items)}] [red]CRASH[/red] {task_file}: {exc}")
                results.append({
                    "task_file": str(task_file),
                    "seed_id": seed.seed_id,
                    "chain": task_file.parent.name,
                    "status": "error",
                    "error": str(exc),
                })

    # Summary
    elapsed = time.time() - t0
    n_pass = sum(1 for r in results if r.get("status") == "pass")
    n_revision = sum(1 for r in results if r.get("status") == "needs_revision")
    n_fail = sum(1 for r in results if r.get("status") == "fail")
    n_error = sum(1 for r in results if r.get("status") == "error")

    console.print(f"\n{'─'*60}")
    console.print(f"[bold]Verification complete[/bold] in {elapsed:.0f}s")
    console.print(f"  pass={n_pass}  revised={n_revision}  fail={n_fail}  error={n_error}  total={len(results)}")

    results_path = log_dir / "verification_results.json"
    results_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    console.print(f"  Results: {results_path}")
    logger.info(f"[verify] DONE [{elapsed:.0f}s] pass={n_pass} revised={n_revision} fail={n_fail} error={n_error}")


if __name__ == "__main__":
    main()
