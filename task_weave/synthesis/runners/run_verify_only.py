"""Run Step 5b verification on existing task packages (skip Steps 1-5).

Usage:
    python -m synthesis.runners.run_verify_only \
        --config synthesis/config_zotero.yaml \
        --step5_json synthesis_logs/zotero/20260523_111502/step5_setup_seed_task_packages.json
"""

from __future__ import annotations

import argparse
import json
import time
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from loguru import logger
from rich.console import Console

from synthesis.capture import _allocate_ports, _remove_container, _start_container, _wait_vm_ready
from synthesis.agent_base import VMHandle
from task_weave.synthesis.synthesize.setup_verifier import run_setup_review, verify_static
from task_weave.synthesis.seed_manifest import SeedRecord, load_seed_manifest
from task_weave.synthesis.adapters import get_adapter


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--step5_json", required=True)
    parser.add_argument("--parallelism", type=int, default=3)
    parser.add_argument("--run-dir", default="", help="Directory for setup verification logs.")
    parser.add_argument("--skip-existing", action="store_true", help="Skip tasks with existing review_result.json in run-dir.")
    args = parser.parse_args()

    console = Console()

    # Load config
    import yaml
    with open(args.config) as f:
        cfg = yaml.safe_load(f)

    # Load task packages
    with open(args.step5_json) as f:
        synthesized = json.load(f)

    logger.info(f"Loaded {len(synthesized)} task packages from {args.step5_json}")

    # Load seeds
    manifest_path = cfg.get("setup_manifest") or cfg.get("explore_manifest")
    seeds = load_seed_manifest(manifest_path)
    seed_map = {s.seed_id: s for s in seeds}

    adapter = get_adapter(cfg["app_name"])
    qcow2_path = cfg["qcow2_path"]
    model_name = cfg["model_name"]
    api_key = cfg["api_key"]
    base_url = cfg.get("base_url", "")
    vm_ready_timeout = cfg.get("explore_vm_ready_timeout", 420)

    # Output dir
    run_dir = Path(args.run_dir) if args.run_dir else Path(args.step5_json).parent / "verify_rerun"
    run_dir.mkdir(parents=True, exist_ok=True)

    # Pre-filter
    tasks_to_verify: list[tuple[int, dict]] = []
    results: list[dict] = [None] * len(synthesized)

    for idx, task_item in enumerate(synthesized):
        pkg = task_item.get("task_package", {})
        if not pkg or task_item.get("task_package_errors"):
            results[idx] = {"skipped": True, "reason": "no_package_or_errors"}
            continue

        existing_review = run_dir / f"{task_item.get('seed_id')}_chain_{task_item.get('chain_index', idx):02d}" / "review_result.json"
        if args.skip_existing and existing_review.exists():
            try:
                results[idx] = json.loads(existing_review.read_text(encoding="utf-8"))
            except Exception:
                results[idx] = {"skipped": True, "reason": "existing_review_unreadable"}
            continue

        static_result = verify_static(pkg)
        if static_result.static_errors:
            results[idx] = static_result.to_dict()
            logger.warning(f"chain_{task_item.get('chain_index', idx)} STATIC FAIL: {static_result.static_errors}")
            continue

        tasks_to_verify.append((idx, task_item))

    logger.info(f"Will VM-verify {len(tasks_to_verify)} tasks (parallelism={args.parallelism})")

    def _verify_one(idx: int, task_item: dict) -> tuple[int, dict]:
        pkg = task_item["task_package"]
        seed_id = task_item["seed_id"]
        seed = seed_map.get(seed_id)
        if not seed:
            return idx, {"skipped": True, "reason": "seed_not_found"}

        container = None
        try:
            ports = _allocate_ports(5000, 1)
            vnc_ports = _allocate_ports(8006, 1)
            cdp_ports = _allocate_ports(9222, 1)
            web_ports = _allocate_ports(8080, 1)
            container = _start_container(
                qcow2_path,
                f"verify_rerun_{seed_id}_{datetime.now().strftime('%H%M%S%f')[:8]}",
                ports[0], vnc_ports[0], cdp_ports[0], web_ports[0],
            )
            if not _wait_vm_ready(ports[0], vm_ready_timeout):
                raise RuntimeError(f"VM not ready on port {ports[0]}")

            vm = VMHandle(vm_ip="localhost", server_port=ports[0])
            log_dir = str(run_dir / f"{seed_id}_chain_{task_item.get('chain_index', idx):02d}")

            review_result = run_setup_review(
                task_package=pkg,
                seed=seed,
                vm=vm,
                model_name=model_name,
                api_key=api_key,
                base_url=base_url,
                max_steps=8,
                log_dir=log_dir,
                console=console,
                adapter=adapter,
            )

            status = review_result.status
            if status == "needs_revision" and review_result.revised_instruction:
                task_item["task_package"]["instruction"] = review_result.revised_instruction
                if review_result.revised_task_guidance:
                    task_item["task_package"]["task_guidance"] = review_result.revised_task_guidance
                task_dir = task_item.get("task_dir", "")
                if task_dir:
                    task_pkg_path = Path(task_dir) / "task_package.json"
                    if task_pkg_path.exists():
                        task_pkg_path.write_text(
                            json.dumps(task_item["task_package"], ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
            logger.info(f"chain_{task_item.get('chain_index', idx)}: {status}")
            return idx, review_result.to_dict()
        except Exception as exc:
            logger.warning(f"chain_{task_item.get('chain_index', idx)} error: {exc}")
            return idx, {"error": str(exc)}
        finally:
            if container is not None:
                _remove_container(container)

    with ThreadPoolExecutor(max_workers=args.parallelism) as executor:
        futures = {}
        for i, (idx, task_item) in enumerate(tasks_to_verify):
            if i > 0:
                time.sleep(5)
            future = executor.submit(_verify_one, idx, task_item)
            futures[future] = idx

        for future in as_completed(futures):
            idx, result_dict = future.result()
            results[idx] = result_dict

    for i in range(len(results)):
        if results[i] is None:
            results[i] = {"skipped": True, "reason": "unknown"}

    # Save
    out_path = run_dir / "step5b_verification_results.json"
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    n_pass = sum(1 for v in results if v.get("status") == "pass")
    n_revision = sum(1 for v in results if v.get("status") == "needs_revision")
    n_fail = sum(1 for v in results if v.get("status") == "fail")
    n_static = sum(1 for v in results if v.get("static_errors"))
    n_skip = sum(1 for v in results if v.get("skipped"))
    logger.info(f"DONE: pass={n_pass}, revised={n_revision}, fail={n_fail}, static_fail={n_static}, skipped={n_skip}")
    logger.info(f"Results saved to {out_path}")


if __name__ == "__main__":
    main()
