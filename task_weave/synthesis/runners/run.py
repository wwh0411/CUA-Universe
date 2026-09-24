"""Minimal file-based Blender synthesis runner."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from loguru import logger
from rich.console import Console

from task_weave.synthesis.capture import load_from_dir
from task_weave.synthesis.steps.tool_deduplication import ToolDeduplicationStep
from task_weave.synthesis.steps.tool_filter import ToolFilterStep
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.explore.capture_file_based import capture_seed_exploration
from task_weave.synthesis.seed_manifest import SeedRecord
from task_weave.synthesis.transform.file_based_tool_fabrication import FileBasedToolFabricationStep
from task_weave.synthesis.transform.seed_semantic_summary import SeedSemanticSummaryStep
from task_weave.synthesis.synthesize.task_package_synthesis import TaskPackageSynthesisStep


def _make_run_dir(log_dir: str | None) -> Path | None:
    if not log_dir:
        return None
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = Path(log_dir) / ts
    run_dir.mkdir(parents=True, exist_ok=True)
    logger.info(f"Run logs will be saved to: {run_dir}")
    return run_dir


def _save_stage(run_dir: Path | None, filename: str, data: dict | list) -> None:
    if run_dir is None:
        return
    def _json_default(obj):
        if isinstance(obj, SeedRecord):
            return obj.to_dict()
        if isinstance(obj, Path):
            return str(obj)
        if hasattr(obj, "to_dict") and callable(obj.to_dict):
            return obj.to_dict()
        raise TypeError(f"Object of type {obj.__class__.__name__} is not JSON serializable")

    out_path = run_dir / filename
    out_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )
    logger.info(f"Saved → {out_path}")


def _saved_screenshot_paths(screenshots_dir: str | None, screenshot_count: int) -> list[str]:
    if not screenshots_dir:
        return []
    base = Path(screenshots_dir)
    return [
        str(base / f"screenshot_{idx:03d}.png")
        for idx in range(1, screenshot_count + 1)
        if (base / f"screenshot_{idx:03d}.png").exists()
    ]


def select_tool_chain(tool_pool: list[dict], max_tools: int = 2) -> list[dict]:
    """Pick a short, deterministic tool chain from the deduplicated pool."""
    if max_tools <= 0:
        return []
    return [dict(item) for item in tool_pool[:max_tools]]


def run_file_based_pipeline(
    *,
    seed: SeedRecord,
    app_description: str,
    adapter: AppAdapter | None = None,
    model_name: str,
    api_key: str,
    base_url: str | None = None,
    vm_ip: str | None = None,
    server_port: int = 5000,
    image_dir: str | None = None,
    num_screenshots: int = 12,
    window_size: int = 4,
    window_stride: int | None = None,
    score_threshold: float = 6.0,
    task_tool_count: int = 2,
    enable_exploration_reasoning: bool = True,
    focus_hint: str | None = None,
    log_dir: str | None = None,
    console: Console | None = None,
    temperature: float = 0.7,
    max_tokens: int = 32768,
) -> dict:
    """Run the minimal file-based pipeline for one seed.

    Flow:
      capture/load screenshots -> tool fabrication -> tool filter ->
      tool dedup -> deterministic tool-chain selection -> task package synthesis
    """
    console = console or Console()
    run_dir = _make_run_dir(log_dir)
    screenshots_dir = str(run_dir / "screenshots") if run_dir else None
    _save_stage(run_dir, "step_index.json", {
        "step0": "Seed capture metadata, exploration context, screenshot paths, and action history.",
        "step0b": "Seed semantic summary input and output.",
        "step1": "Tool fabrication output from screenshot windows.",
        "step2": "Tool scoring and filtering.",
        "step3": "Tool deduplication result.",
        "step4": "Selected tool chain for synthesis.",
        "step5": "Task package synthesis result.",
    })

    console.rule("[bold blue]Stage 0 — Seed Exploration Capture")
    if vm_ip:
        image_data_urls, action_history = capture_seed_exploration(
            vm_ip=vm_ip,
            server_port=server_port,
            seed=seed,
            n=num_screenshots,
            model_name=model_name,
            base_url=base_url,
            api_key=api_key,
            save_dir=screenshots_dir,
            focus_hint=focus_hint,
            app_description=app_description,
        )
    elif image_dir:
        image_data_urls = load_from_dir(image_dir, num_images=num_screenshots)
        action_history = []
    else:
        raise ValueError("Either vm_ip or image_dir must be provided.")

    console.print(f"[bold]Acquired [green]{len(image_data_urls)}[/green] screenshot(s)[/bold]\n")
    screenshot_paths = _saved_screenshot_paths(screenshots_dir, len(image_data_urls))
    _save_stage(run_dir, "step0_seed_capture.json", {
        "seed_id": seed.seed_id,
        "screenshot_count": len(image_data_urls),
        "action_history_count": len(action_history),
    })
    _save_stage(run_dir, "step0_exploration_context.json", {
        "seed_id": seed.seed_id,
        "app_description": app_description,
        "focus_hint": focus_hint or "",
        "seed_prompt_block": seed.to_prompt_block(),
        "screenshot_paths": screenshot_paths,
    })
    if action_history and run_dir:
        _save_stage(run_dir, "step0_action_history.json", action_history)

    console.rule("[bold blue]Stage 0.5 — Seed Semantic Summary")
    semantic_step = SeedSemanticSummaryStep()
    semantic_ctx = {
        "seed_record": seed,
        "image_data_urls": image_data_urls[: min(window_size, len(image_data_urls))],
    }
    _save_stage(run_dir, "step0b_seed_semantic_summary_input.json", semantic_step.build_debug_payload(
        semantic_ctx,
        screenshot_paths=screenshot_paths[: min(window_size, len(screenshot_paths))],
    ))
    semantic_ctx = semantic_step.run(
        semantic_ctx,
        model_name,
        base_url,
        api_key,
        console,
        temperature=0.2,
        max_tokens=max_tokens,
    )
    seed_semantic_summary = semantic_ctx.get("seed_semantic_summary", {})
    seed_semantic_summary_errors = semantic_ctx.get("seed_semantic_summary_errors", [])
    _save_stage(run_dir, "step0b_seed_semantic_summary.json", {
        "seed_id": seed.seed_id,
        "seed_semantic_summary": seed_semantic_summary,
        "seed_semantic_summary_errors": seed_semantic_summary_errors,
    })

    fabrication_step = FileBasedToolFabricationStep()
    filter_step = ToolFilterStep()
    dedup_step = ToolDeduplicationStep()
    task_package_step = TaskPackageSynthesisStep()

    console.rule("[bold blue]Stage 1 — File-Based Tool Fabrication")
    tool_candidates: list[dict] = []
    stride = window_stride or window_size
    window_starts = list(range(0, len(image_data_urls) - window_size + 1, stride))
    if not window_starts:
        window_starts = [0]
    num_windows = len(window_starts)

    for win_num, win_idx in enumerate(window_starts, 1):
        window_urls = image_data_urls[win_idx: win_idx + window_size]
        console.rule(f"[dim]Window {win_num}/{num_windows}")

        ctx: dict = {
            "seed_record": seed,
            "image_data_urls": window_urls,
            "image_data_url": window_urls[0],
            "app_description": app_description,
            "seed_semantic_summary": seed_semantic_summary,
        }
        if enable_exploration_reasoning and action_history:
            window_reasoning = [
                action_history[j].get("thought", "")
                for j in range(win_idx, min(win_idx + window_size, len(action_history)))
            ]
            ctx["window_reasoning"] = [item for item in window_reasoning if item]

        ctx = fabrication_step.run(
            ctx,
            model_name,
            base_url,
            api_key,
            console,
            temperature=temperature,
            max_tokens=max_tokens,
        )

        spec = ctx.get("fabricated_tool_spec", {})
        name = spec.get("name", "").strip()
        description = spec.get("description", "").strip()
        rationale = ctx.get("fabricated_tool_rationale", "")
        if name:
            tool_candidates.append({
                "name": name,
                "description": description,
                "rationale": rationale,
            })

    _save_stage(run_dir, "step1_tool_fabrication.json", {
        "seed_id": seed.seed_id,
        "tool_candidates": tool_candidates,
    })

    console.rule("[bold blue]Stage 2 — Tool Filtering")
    if tool_candidates:
        filter_ctx = {
            "tool_candidates": tool_candidates,
            "score_threshold": score_threshold,
        }
        filter_ctx = filter_step.run(
            filter_ctx,
            model_name,
            base_url,
            api_key,
            console,
            temperature=0.3,
            max_tokens=max_tokens,
        )
        scored_tools = filter_ctx.get("scored_tools", [])
        filtered_tools = filter_ctx.get("filtered_tools", [])
    else:
        scored_tools = []
        filtered_tools = []
    _save_stage(run_dir, "step2_tool_filter.json", {
        "seed_id": seed.seed_id,
        "score_threshold": score_threshold,
        "scored_tools": scored_tools,
        "filtered_tools": filtered_tools,
    })

    console.rule("[bold blue]Stage 3 — Tool Deduplication")
    if filtered_tools:
        dedup_ctx = {"filtered_tools": filtered_tools}
        dedup_ctx = dedup_step.run(
            dedup_ctx,
            model_name,
            base_url,
            api_key,
            console,
            temperature=0.3,
            max_tokens=max_tokens,
        )
        tool_pool = dedup_ctx.get("tool_pool", [])
    else:
        tool_pool = []
    _save_stage(run_dir, "step3_tool_deduplication.json", {
        "seed_id": seed.seed_id,
        "tool_pool": tool_pool,
    })

    console.rule("[bold blue]Stage 4 — Tool Chain Selection")
    tool_chain = select_tool_chain(tool_pool, max_tools=task_tool_count)
    console.print(f"Selected [bold]{len(tool_chain)}[/bold] tool(s) for task package synthesis.\n")
    _save_stage(run_dir, "step4_tool_chain.json", {
        "seed_id": seed.seed_id,
        "task_tool_count": task_tool_count,
        "tool_chain": tool_chain,
    })

    console.rule("[bold blue]Stage 5 — Task Package Synthesis")
    package_ctx = {
        "seed_record": seed,
        "tool_chain": tool_chain,
        "adapter": adapter,
        "app_description": app_description,
        "exploration_reasoning": "\n".join(item.get("thought", "") for item in action_history if item.get("thought")),
        "image_data_urls": image_data_urls[:window_size],
        "seed_semantic_summary": seed_semantic_summary,
    }
    package_ctx = task_package_step.run(
        package_ctx,
        model_name,
        base_url,
        api_key,
        console,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    task_package = package_ctx.get("task_package", {})
    task_package_errors = package_ctx.get("task_package_errors", [])
    task_package_warnings = package_ctx.get("task_package_warnings", [])
    _save_stage(run_dir, "step5_task_package.json", {
        "seed_id": seed.seed_id,
        "task_package": task_package,
        "task_package_errors": task_package_errors,
        "task_package_warnings": task_package_warnings,
    })

    return {
        "seed_id": seed.seed_id,
        "image_data_urls": image_data_urls,
        "action_history": action_history,
        "seed_semantic_summary": seed_semantic_summary,
        "seed_semantic_summary_errors": seed_semantic_summary_errors,
        "tool_candidates": tool_candidates,
        "scored_tools": scored_tools,
        "filtered_tools": filtered_tools,
        "tool_pool": tool_pool,
        "tool_chain": tool_chain,
        "task_package": task_package,
        "task_package_errors": task_package_errors,
        "task_package_warnings": task_package_warnings,
        "run_dir": str(run_dir) if run_dir else "",
    }
