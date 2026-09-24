"""Multi-app task synthesis runner.

Entry point for generating multi-app tasks from single-app task pools.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from loguru import logger
from rich.console import Console

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

from task_weave.synthesis.synthesize.multi_app_selection import (
    select_multi_app_candidates,
)
from task_weave.synthesis.synthesize.multi_app_fusion import batch_fuse_tasks


def load_task_packages(task_dir: Path) -> list[dict]:
    """Load all task packages from a directory."""
    packages = []

    for task_path in task_dir.glob("*/task_package.json"):
        try:
            with open(task_path, "r", encoding="utf-8") as f:
                pkg = json.load(f)
                pkg["task_dir"] = str(task_path.parent)
                packages.append(pkg)
        except Exception as exc:
            logger.warning(f"Failed to load {task_path}: {exc}")

    logger.info(f"Loaded {len(packages)} task packages from {task_dir}")
    return packages


def group_by_app(packages: list[dict]) -> dict[str, list[dict]]:
    """Group task packages by app name."""
    by_app = {}

    for pkg in packages:
        apps = pkg.get("related_apps", [])
        if not apps:
            logger.warning(f"Task {pkg.get('id')} has no related_apps")
            continue

        app = apps[0]  # Single-app tasks have one app
        if app not in by_app:
            by_app[app] = []
        by_app[app].append(pkg)

    for app, tasks in by_app.items():
        logger.info(f"  {app}: {len(tasks)} tasks")

    return by_app


def save_fused_tasks(
    fused_tasks: list[dict],
    output_dir: Path,
) -> None:
    """Save fused multi-app tasks."""
    output_dir.mkdir(parents=True, exist_ok=True)

    # Save summary
    summary = {
        "total_tasks": len(fused_tasks),
        "app_combinations": {},
        "workflow_types": {},
    }

    for task in fused_tasks:
        # Count app combinations
        apps = tuple(sorted(task["related_apps"]))
        app_key = " + ".join(apps)
        summary["app_combinations"][app_key] = summary["app_combinations"].get(app_key, 0) + 1

        # Count workflow types
        wf_type = task.get("workflow_type", "unknown")
        summary["workflow_types"][wf_type] = summary["workflow_types"].get(wf_type, 0) + 1

        # Save individual task
        task_dir = output_dir / task["id"]
        task_dir.mkdir(exist_ok=True)

        with open(task_dir / "task_package.json", "w", encoding="utf-8") as f:
            json.dump(task, f, indent=2, ensure_ascii=False)

    # Save summary
    with open(output_dir / "multi_app_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    logger.info(f"Saved {len(fused_tasks)} multi-app tasks to {output_dir}")
    logger.info(f"App combinations: {summary['app_combinations']}")
    logger.info(f"Workflow types: {summary['workflow_types']}")


def main():
    parser = argparse.ArgumentParser(description="Generate multi-app tasks from single-app task pools")

    # Input
    parser.add_argument(
        "--input-dirs",
        nargs="+",
        required=True,
        help="Directories containing single-app task packages (e.g., ./blender_tasks ./gimp_tasks)",
    )

    # Output
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Output directory for multi-app tasks",
    )

    # Generation parameters
    parser.add_argument(
        "--min-tasks",
        type=int,
        default=20,
        help="Minimum number of multi-app tasks to generate",
    )
    parser.add_argument(
        "--max-tasks",
        type=int,
        default=50,
        help="Maximum number of multi-app tasks to generate",
    )
    parser.add_argument(
        "--allow-3app",
        action="store_true",
        help="Allow 3-app combinations (not implemented yet)",
    )
    parser.add_argument(
        "--min-feasibility",
        type=float,
        default=0.6,
        help="Minimum LLM feasibility score to keep a fused task",
    )

    # LLM parameters
    parser.add_argument(
        "--model",
        default="kimi-k2-5",
        help="LLM model name",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("OPENAI_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        help="LLM API base URL",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("OPENAI_API_KEY", "") or os.environ.get("KIMI_API_KEY", ""),
        help="LLM API key",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.7,
        help="LLM temperature",
    )

    args = parser.parse_args()

    if not args.api_key:
        raise SystemExit("Error: --api-key or OPENAI_API_KEY/KIMI_API_KEY environment variable required")

    console = Console()

    # Load single-app tasks
    console.print("[bold blue]Loading single-app task packages...[/bold blue]")
    all_packages = []
    for input_dir in args.input_dirs:
        packages = load_task_packages(Path(input_dir))
        all_packages.extend(packages)

    if not all_packages:
        raise SystemExit("Error: No task packages found in input directories")

    # Group by app
    console.print("\n[bold blue]Grouping tasks by app...[/bold blue]")
    packages_by_app = group_by_app(all_packages)

    if len(packages_by_app) < 2:
        raise SystemExit("Error: Need at least 2 different apps to generate multi-app tasks")

    # Select candidates
    console.print(f"\n[bold blue]Selecting {args.min_tasks}-{args.max_tasks} compatible task pairs...[/bold blue]")
    candidates = select_multi_app_candidates(
        task_packages_by_app=packages_by_app,
        min_pairs=args.min_tasks,
        max_pairs=args.max_tasks,
        allow_3app=args.allow_3app,
    )

    if not candidates:
        raise SystemExit("Error: No compatible task pairs found")

    console.print(f"Selected {len(candidates)} candidate pairs")

    # Fuse tasks with LLM
    console.print(f"\n[bold blue]Fusing tasks with LLM ({args.model})...[/bold blue]")
    fused_tasks = batch_fuse_tasks(
        task_combos=candidates,
        model_name=args.model,
        api_key=args.api_key,
        base_url=args.base_url,
        temperature=args.temperature,
        min_feasibility=args.min_feasibility,
    )

    if not fused_tasks:
        raise SystemExit("Error: No tasks passed feasibility threshold")

    # Save results
    console.print(f"\n[bold blue]Saving {len(fused_tasks)} multi-app tasks...[/bold blue]")
    save_fused_tasks(fused_tasks, args.output_dir)

    console.print(f"\n[bold green]✓ Done! Generated {len(fused_tasks)} multi-app tasks[/bold green]")
    console.print(f"Output directory: {args.output_dir}")


if __name__ == "__main__":
    main()
