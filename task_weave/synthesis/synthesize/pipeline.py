"""Thin orchestration helpers for the file-based synthesis pipeline."""

from __future__ import annotations

from rich.console import Console

from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.seed_manifest import SeedRecord
from task_weave.synthesis.synthesize.task_package_synthesis import TaskPackageSynthesisStep


def build_task_package_context(
    seed: SeedRecord,
    tool_chain: list[dict],
    adapter: AppAdapter | None = None,
    app_description: str = "Blender file-based task synthesis",
    exploration_reasoning: str = "",
    image_data_urls: list[str] | None = None,
    seed_semantic_summary: dict | None = None,
    support_runs: list[dict] | None = None,
) -> dict:
    return {
        "seed_record": seed,
        "tool_chain": tool_chain,
        "adapter": adapter,
        "app_description": app_description,
        "exploration_reasoning": exploration_reasoning,
        "image_data_urls": list(image_data_urls or []),
        "seed_semantic_summary": dict(seed_semantic_summary or {}),
        "support_runs": list(support_runs or []),
    }


def run_task_package_for_seed(
    seed: SeedRecord,
    tool_chain: list[dict],
    model_name: str,
    base_url: str,
    api_key: str,
    adapter: AppAdapter | None = None,
    app_description: str = "Blender file-based task synthesis",
    exploration_reasoning: str = "",
    image_data_urls: list[str] | None = None,
    seed_semantic_summary: dict | None = None,
    support_runs: list[dict] | None = None,
    console: Console | None = None,
    temperature: float = 0.4,
    max_tokens: int = 16384,
) -> dict:
    console = console or Console()
    ctx = build_task_package_context(
        seed=seed,
        tool_chain=tool_chain,
        adapter=adapter,
        app_description=app_description,
        exploration_reasoning=exploration_reasoning,
        image_data_urls=image_data_urls,
        seed_semantic_summary=seed_semantic_summary,
        support_runs=support_runs,
    )
    step = TaskPackageSynthesisStep()
    return step.run(
        ctx,
        model_name=model_name,
        base_url=base_url,
        api_key=api_key,
        console=console,
        temperature=temperature,
        max_tokens=max_tokens,
    )
