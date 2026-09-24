"""Multi-seed orchestration for the file-based synthesis pipeline."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import time
from pathlib import Path
from typing import Any

from loguru import logger
from rich.console import Console

from task_weave.synthesis.synthesize.artifact import materialize_task_package
from task_weave.synthesis.synthesize.setup_verifier import SetupReviewResult, run_setup_review, verify_static
from task_weave.synthesis.explore.capture_file_based import capture_seed_exploration
from task_weave.synthesis.adapters import get_adapter
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.transform.chain_utils import (
    _aggregate_global_tool_pool,
    _build_chain_support_context,
    _distribute_chains_to_seeds,
    _filter_distributed_chains_for_seeds,
    _generate_filtered_trajectories,
    _normalize_tool_candidates,
    _select_seed_chains_with_llm,
)
from task_weave.synthesis.explore.docker_exploration import _run_parallel_docker_explorations
from task_weave.synthesis.explore.goals import DEFAULT_GOAL_ORDER, normalize_goal_specs
from task_weave.synthesis.explore.introspection import introspect_seed
from task_weave.synthesis.synthesize.pipeline import run_task_package_for_seed
from task_weave.synthesis.runners.run import _make_run_dir, _save_stage
from task_weave.synthesis.seed_manifest import SeedRecord
from task_weave.synthesis.transform.file_based_tool_fabrication import FileBasedToolFabricationStep
from task_weave.synthesis.transform.seed_semantic_summary import SeedSemanticSummaryStep
from task_weave.synthesis.transform.tool_enrichment import _enrich_tool_pool
from task_weave.synthesis.transform.tool_chain_cleanup import ToolChainCleanupStep

from synthesis.steps.tool_filter import ToolFilterStep


def build_metadata_semantic_prior(seed: SeedRecord) -> dict[str, Any]:
    md = seed.metadata
    lvis = [str(x) for x in md.get("dataset_lvis_categories") or [] if str(x).strip()]
    categories = [str(x) for x in md.get("dataset_categories") or [] if str(x).strip()]
    tags = [str(x) for x in md.get("dataset_tags") or [] if str(x).strip()]
    dataset_name = str(md.get("dataset_name") or "").strip()
    description = str(md.get("dataset_description") or "").strip()
    if not description:
        description = str(md.get("description") or "").strip()
    original_filename = str(md.get("original_filename") or "").strip()
    text_blob = " ".join(
        part for part in [original_filename, description, dataset_name, *tags, *categories, *lvis] if part
    ).lower()

    semantic_patterns = [
        ("neural network architecture diagram", ["neural", "cvnn", "lstm", "convlstm", "autoencoder", "pipeline"]),
        ("decision flowchart", ["flowchart", "decision", "branch", "coffee"]),
        ("taxonomy tree diagram", ["taxonomy", "species", "tree", "conifers", "broadleaves"]),
        ("system architecture diagram", ["architecture", "cluster", "nifi", "big data", "persona", "toolchain"]),
        ("process workflow diagram", ["workflow", "closed loop", "pipeline", "harness", "strategy"]),
    ]

    inferred_likely = ""
    inferred_labels: list[str] = []
    inferred_affordances: list[str] = []
    for label, keywords in semantic_patterns:
        if any(keyword in text_blob for keyword in keywords):
            inferred_likely = label
            break

    if "neural network" in inferred_likely:
        inferred_labels = ["neural network diagram", "model architecture", "layered pipeline"]
        inferred_affordances = [
            "restyle network layers",
            "rename layer labels",
            "add or remove a layer block",
            "update connector labels or routing",
            "export the architecture diagram",
        ]
    elif inferred_likely == "decision flowchart":
        inferred_labels = ["decision flowchart", "branching workflow", "diagram"]
        inferred_affordances = [
            "restyle decision and outcome shapes",
            "add or remove a branch",
            "rename decision labels",
            "reorganize layout for readability",
            "export the flowchart",
        ]
    elif inferred_likely == "taxonomy tree diagram":
        inferred_labels = ["taxonomy tree", "hierarchy diagram", "classification chart"]
        inferred_affordances = [
            "rename taxonomy labels",
            "reorganize hierarchy layout",
            "restyle category groups",
            "remove outdated connectors",
            "export the hierarchy diagram",
        ]
    elif inferred_likely == "system architecture diagram":
        inferred_labels = ["system architecture", "infrastructure diagram", "component map"]
        inferred_affordances = [
            "restyle component groups",
            "add an annotation layer",
            "duplicate a page or view",
            "reorganize layout for readability",
            "export the architecture diagram",
        ]
    elif inferred_likely == "process workflow diagram":
        inferred_labels = ["workflow diagram", "process pipeline", "system flow"]
        inferred_affordances = [
            "rename process steps",
            "restyle workflow stages",
            "add an intermediate step",
            "reorganize flow layout",
            "export the workflow diagram",
        ]

    if lvis:
        likely = lvis[0]
        confidence = 0.9
    elif categories:
        likely = categories[0]
        confidence = 0.7
    elif inferred_likely:
        likely = inferred_likely
        confidence = 0.85 if description or original_filename else 0.7
    elif dataset_name:
        likely = dataset_name
        confidence = 0.5
    else:
        likely = "unknown"
        confidence = 0.0

    labels: list[str] = []
    for item in [likely, original_filename, description, dataset_name, *inferred_labels, *lvis, *categories, *tags]:
        if item and item not in labels:
            labels.append(item)

    observations: list[str] = []
    if dataset_name:
        observations.append(f"Dataset name suggests: {dataset_name}")
    if original_filename:
        observations.append(f"Filename suggests: {original_filename}")
    if description:
        observations.append(f"Description suggests: {description}")
    if lvis:
        observations.append(f"LVIS categories: {', '.join(lvis[:3])}")
    if categories:
        observations.append(f"Dataset categories: {', '.join(categories[:3])}")
    if tags:
        observations.append(f"Dataset tags: {', '.join(tags[:5])}")
    if inferred_likely:
        observations.append(f"Textual semantic prior suggests: {inferred_likely}")

    affordances: list[str] = list(inferred_affordances)
    if seed.metadata.get("mesh_object_count", 0):
        affordances.extend([
            "rename main object",
            "inspect object structure",
            "change material color",
        ])
    if seed.metadata.get("material_count", 0):
        affordances.append("edit material appearance")
    if seed.format.lower() == "glb":
        affordances.append("scale imported asset if necessary")

    if str(seed.metadata.get("seed_id") or seed.seed_id).startswith("gimp_"):
        unsupported_gimp_goal_terms = (
            "remove",
            "clean background",
            "content-aware",
            "content aware",
            "clone",
            "heal",
            "inpaint",
            "seamless",
        )
        affordances = [
            item for item in affordances
            if not any(term in str(item).lower() for term in unsupported_gimp_goal_terms)
        ]
        md_targets = seed.metadata.get("safe_edit_targets") or []
        if isinstance(md_targets, list):
            for target in md_targets:
                target_text = str(target)
                lowered = target_text.lower()
                if any(term in lowered for term in unsupported_gimp_goal_terms):
                    continue
                if target_text and target_text not in affordances:
                    affordances.append(target_text)

    # Bibliography / reference manager seeds (bib, ris)
    sample_titles = md.get("sample_titles") or []
    sample_authors = md.get("sample_authors") or []
    items = md.get("items") or []  # per-entry structured data
    entry_count = md.get("entry_count", 0)
    entry_types = md.get("entry_types") or {}
    year_range = md.get("year_range")

    if sample_titles:
        if not inferred_likely:
            likely = "bibliography / reference collection"
            confidence = 0.9
        # Use per-entry structured info if available
        if items:
            item_descs = []
            for it in items[:10]:
                parts = [it.get("title", "untitled")]
                if it.get("authors"):
                    parts.append(f"by {it['authors']}")
                if it.get("year"):
                    parts.append(f"({it['year']})")
                item_descs.append(" ".join(parts))
            observations.append(f"Contains {entry_count} entries:")
            for desc in item_descs:
                observations.append(f"  - {desc}")
        else:
            observations.append(f"Contains {entry_count} entries: {', '.join(sample_titles[:5])}")
            if sample_authors:
                observations.append(f"Authors include: {', '.join(sample_authors[:5])}")
        if year_range:
            observations.append(f"Year range: {year_range[0]}–{year_range[1]}")
        if entry_types:
            observations.append(f"Entry types: {entry_types}")
        labels = [t for t in sample_titles[:5]] + labels
        affordances.extend([
            "organize items into collections",
            "tag items by topic",
            "export citations in BibTeX/RIS format",
            "add notes to items",
            "search and filter by author/title/keyword",
        ])

    return {
        "likely_asset_type": likely or "unknown",
        "confidence": confidence,
        "one_sentence_caption": description or dataset_name or "Metadata-only semantic prior for this imported asset.",
        "plausible_user_labels": labels[:10],
        "semantic_observations": observations[:10],
        "task_affordances": affordances[:10],
    }


def _saved_screenshot_paths(screenshots_dir: str | None, screenshot_count: int) -> list[str]:
    if not screenshots_dir:
        return []
    base = Path(screenshots_dir)
    return [
        str(base / f"screenshot_{idx:03d}.png")
        for idx in range(1, screenshot_count + 1)
        if (base / f"screenshot_{idx:03d}.png").exists()
    ]


def _load_screenshots_as_data_urls(paths: list[str]) -> list[str]:
    """Load screenshot files from disk and convert to base64 data URLs."""
    import base64

    data_urls: list[str] = []
    for path in paths:
        p = Path(path)
        if not p.exists():
            continue
        try:
            raw = p.read_bytes()
            b64 = base64.b64encode(raw).decode("ascii")
            data_urls.append(f"data:image/png;base64,{b64}")
        except Exception:
            continue
    return data_urls


def _load_explore_support_context(support_ctx_path: Path) -> list[dict[str, Any]]:
    """Rebuild explore_runs from saved support context for resume mode.

    Loads screenshot files from disk on demand so that
    _build_chain_support_context has the image_data_urls it needs.
    """
    raw = json.loads(support_ctx_path.read_text(encoding="utf-8"))
    runs: list[dict[str, Any]] = []
    for entry in raw:
        screenshot_paths = entry.get("screenshot_paths", [])
        image_data_urls = _load_screenshots_as_data_urls(screenshot_paths)
        runs.append({
            "seed_id": entry.get("seed_id", ""),
            "goal_name": entry.get("goal_name", ""),
            "run_dir": entry.get("run_dir", ""),
            "filtered_tools": entry.get("filtered_tools", []),
            "tool_candidates": entry.get("tool_candidates", []),
            "action_history": entry.get("action_history", []),
            "image_data_urls": image_data_urls,
        })
    return runs


def _failed_exploration_result(
    *,
    seed: SeedRecord,
    goal_name: str,
    run_dir: str,
    exc: Exception,
) -> dict[str, Any]:
    message = f"{type(exc).__name__}: {exc}"
    logger.exception(f"[file_based_exploration] {seed.seed_id} / {goal_name} failed: {message}")
    return {
        "seed_id": seed.seed_id,
        "goal_name": goal_name,
        "run_dir": run_dir,
        "image_data_urls": [],
        "action_history": [],
        "seed_semantic_summary": {},
        "seed_semantic_summary_errors": [],
        "tool_candidates": [],
        "scored_tools": [],
        "filtered_tools": [],
        "stage_error": message,
    }


def run_file_based_exploration(
    *,
    seed: SeedRecord,
    goal_name: str,
    goal_prompt: str,
    app_description: str,
    model_name: str,
    api_key: str,
    base_url: str | None,
    vm_ip: str,
    server_port: int,
    num_screenshots: int,
    window_size: int,
    window_stride: int | None = None,
    score_threshold: float,
    log_dir: str | None,
    console: Console,
    temperature: float,
    max_tokens: int,
    adapter: AppAdapter | None = None,
) -> dict[str, Any]:
    run_dir = _make_run_dir(log_dir)
    screenshots_dir = str(run_dir / "screenshots") if run_dir else None
    focus_hint = goal_prompt
    _save_stage(run_dir, "step_index.json", {
        "step0": "Seed capture metadata, exploration context, screenshot paths, and action history.",
        "step0b": "Seed semantic summary input and output.",
        "step1": "Tool fabrication output from screenshot windows.",
        "step2": "Tool scoring and filtering.",
    })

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
        adapter=adapter,
    )
    _save_stage(run_dir, "step0_seed_capture.json", {
        "seed_id": seed.seed_id,
            "goal_name": goal_name,
        "screenshot_count": len(image_data_urls),
        "action_history_count": len(action_history),
    })
    screenshot_paths = _saved_screenshot_paths(screenshots_dir, len(image_data_urls))
    _save_stage(run_dir, "step0_exploration_context.json", {
        "seed_id": seed.seed_id,
        "goal_name": goal_name,
        "app_description": app_description,
        "focus_hint": focus_hint,
        "seed_prompt_block": seed.to_prompt_block(),
        "screenshot_paths": screenshot_paths,
    })
    if action_history and run_dir:
        _save_stage(run_dir, "step0_action_history.json", action_history)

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
        "goal_name": goal_name,
        "seed_semantic_summary": seed_semantic_summary,
        "seed_semantic_summary_errors": seed_semantic_summary_errors,
    })

    fabrication_step = FileBasedToolFabricationStep()
    tool_candidates: list[dict[str, Any]] = []
    stride = window_stride or window_size
    window_starts = list(range(0, len(image_data_urls) - window_size + 1, stride))
    if not window_starts:
        window_starts = [0]
    for win_idx in window_starts:
        window_urls = image_data_urls[win_idx: win_idx + window_size]
        ctx = {
            "seed_record": seed,
            "image_data_urls": window_urls,
            "image_data_url": window_urls[0],
            "app_description": app_description,
            "seed_semantic_summary": seed_semantic_summary,
            "window_reasoning": [
                action_history[j].get("thought", "")
                for j in range(win_idx, min(win_idx + window_size, len(action_history)))
                if action_history[j].get("thought", "")
            ],
        }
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
        if name:
            tool_candidates.append({
                "name": name,
                "description": spec.get("description", "").strip(),
                "rationale": ctx.get("fabricated_tool_rationale", ""),
                "goal_name": goal_name,
                "seed_id": seed.seed_id,
            })

    _save_stage(run_dir, "step1_tool_fabrication.json", {
        "seed_id": seed.seed_id,
        "goal_name": goal_name,
        "tool_candidates": tool_candidates,
    })

    filter_step = ToolFilterStep()
    if tool_candidates:
        filter_ctx = filter_step.run(
            {
                "tool_candidates": tool_candidates,
                "score_threshold": score_threshold,
            },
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
        "goal_name": goal_name,
        "scored_tools": scored_tools,
        "filtered_tools": filtered_tools,
    })

    return {
        "seed_id": seed.seed_id,
        "goal_name": goal_name,
        "run_dir": str(run_dir) if run_dir else "",
        "image_data_urls": image_data_urls,
        "action_history": action_history,
        "seed_semantic_summary": seed_semantic_summary,
        "seed_semantic_summary_errors": seed_semantic_summary_errors,
        "tool_candidates": tool_candidates,
        "scored_tools": scored_tools,
        "filtered_tools": filtered_tools,
    }


def run_split_seed_pipeline(
    *,
    explore_seeds: list[SeedRecord],
    setup_seeds: list[SeedRecord],
    app_description: str,
    adapter: AppAdapter | None = None,
    model_name: str,
    api_key: str,
    base_url: str | None = None,
    qcow2_path: str | None = None,
    vm_ip: str | None = None,
    server_port: int = 5000,
    exploration_goals: list[str | dict[str, Any]] | None = None,
    num_screenshots: int = 6,
    window_size: int = 4,
    window_stride: int | None = None,
    score_threshold: float = 6.0,
    tasks_per_seed: int | None = None,
    chain_score_threshold: float = 7.0,
    trajectory_score_threshold: float = 6.0,
    trajectory_llm_ratio: float = 0.6,
    min_tools_per_chain: int = 2,
    max_tools_per_chain: int = 2,
    max_candidate_chains: int = 6,
    trajectory_generation_count: int | None = None,
    use_llm_chain_selection: bool = True,
    task_support_max_images: int | None = 4,
    task_support_max_actions: int | None = 0,
    max_parallel_explore_jobs: int | None = None,
    max_parallel_synthesis_jobs: int | None = None,
    max_parallel_verification_jobs: int | None = None,
    explore_startup_retries: int = 2,
    explore_vm_ready_timeout: int = 420,
    enable_cli_planning: bool = False,
    enable_agent_validation: bool = False,
    enable_setup_verification: bool = False,
    validation_vm_ip: str | None = None,
    validation_server_port: int = 5000,
    validation_chromium_port: int = 9222,
    validation_vnc_port: int = 8006,
    validation_web_port: int = 8080,
    validation_qcow2_path: str | None = None,
    validation_output_dir: str | None = None,
    validation_max_steps: int = 12,
    validation_sleep_after_step: float = 2.0,
    log_dir: str | None = None,
    output_dir: str | None = None,
    resume_from_tool_pool: str | None = None,
    resume_from_candidate_chains: str | None = None,
    explore_only: bool = False,
    console: Console | None = None,
    temperature: float = 0.7,
    max_tokens: int = 32768,
) -> dict[str, Any]:
    console = console or Console()
    run_dir = _make_run_dir(log_dir)
    t0 = time.time()

    def _elapsed() -> str:
        return f"{time.time() - t0:.1f}s"

    goals = normalize_goal_specs(exploration_goals or (adapter.get_exploration_goals() if adapter else list(DEFAULT_GOAL_ORDER)))
    jobs = [
        {"seed": seed, "goal_name": goal["name"], "goal_prompt": goal["prompt"]}
        for seed in explore_seeds
        for goal in goals
    ]

    # ── Plan ──────────────────────────────────────────────────────────────
    console.rule("[bold blue]Pipeline Plan")
    console.print(f"  Explore seeds: {len(explore_seeds)}")
    console.print(f"  Setup seeds:   {len(setup_seeds)}")
    console.print(f"  Goals:         {', '.join(goal['name'] for goal in goals)}")
    console.print(f"  Explore jobs:  {len(jobs)} (= {len(explore_seeds)} seeds × {len(goals)} goals)")
    console.print(f"  Parallel VMs:  {max_parallel_explore_jobs or 'all at once'}")
    console.print(f"  Screenshots:   {num_screenshots} per job, window={window_size}, stride={window_stride or window_size}")
    console.print(f"  Chain select:  score threshold ≥ {chain_score_threshold}")
    console.print(f"  Run dir:       {run_dir}\n")
    logger.info(f"[pipeline] START — {len(jobs)} explore jobs, {len(setup_seeds)} setup seeds")

    # ── Resume from existing tool pool (skip Stage 1 & 2) ────────────────
    explore_runs: list[dict[str, Any]] = []
    scored_tools: list[dict[str, Any]] = []
    filtered_tools: list[dict[str, Any]] = []
    tool_pool: list[dict[str, Any]] = []

    if resume_from_tool_pool:
        tool_pool_path = Path(resume_from_tool_pool)
        if not tool_pool_path.exists():
            raise FileNotFoundError(f"resume_from_tool_pool file not found: {resume_from_tool_pool}")
        tool_pool = json.loads(tool_pool_path.read_text(encoding="utf-8"))
        tool_pool = _normalize_tool_candidates(tool_pool, adapter)
        if adapter:
            tool_pool = adapter.finalize_tool_pool(tool_pool)
        logger.info(f"[pipeline] RESUMED from tool pool: {len(tool_pool)} tools from {resume_from_tool_pool}")
        console.print(f"\n  [yellow]⟳ Resumed[/yellow]: {len(tool_pool)} tools from {tool_pool_path.name}\n")
        _save_stage(run_dir, "step3_explore_global_tool_pool.json", tool_pool)

        # Restore explore_runs from support context (for _build_chain_support_context)
        support_ctx_path = tool_pool_path.parent / "step3_explore_support_context.json"
        if support_ctx_path.exists():
            explore_runs = _load_explore_support_context(support_ctx_path)
            logger.info(f"[pipeline] Loaded support context: {len(explore_runs)} explore runs from {support_ctx_path.name}")
            console.print(f"  [yellow]⟳ Support context[/yellow]: {len(explore_runs)} explore runs\n")
        else:
            logger.warning("[pipeline] No support context found — task synthesis will lack exploration evidence")
            console.print("  [yellow]⚠ No support context found[/yellow] — tasks may lack visual grounding\n")

    if not resume_from_tool_pool:
        # ── Stage 1: Exploration ──────────────────────────────────────────────
        console.rule("[bold blue]Stage 1/4 — Exploration")
        if qcow2_path:
            explore_runs = _run_parallel_docker_explorations(
                qcow2_path=qcow2_path,
                jobs=jobs,
                app_description=app_description,
                model_name=model_name,
                api_key=api_key,
                base_url=base_url,
                num_screenshots=num_screenshots,
                window_size=window_size,
                window_stride=window_stride,
                score_threshold=score_threshold,
                log_dir=str((run_dir or Path(log_dir or ".")).resolve() / "explore_runs"),
                temperature=temperature,
                max_tokens=max_tokens,
                max_parallel_jobs=max_parallel_explore_jobs,
                startup_retries=explore_startup_retries,
                vm_ready_timeout=explore_vm_ready_timeout,
                adapter=adapter,
            )
        elif vm_ip:
            console.rule("[bold blue]Sequential Exploration")
            for job in jobs:
                job_log_dir = str((run_dir or Path(log_dir or ".")).resolve() / "explore_runs" / f"{job['seed'].seed_id}_{job['goal_name']}")
                try:
                    explore_runs.append(
                        run_file_based_exploration(
                            seed=job["seed"],
                            goal_name=job["goal_name"],
                            goal_prompt=job["goal_prompt"],
                            app_description=app_description,
                            model_name=model_name,
                            api_key=api_key,
                            base_url=base_url,
                            vm_ip=vm_ip,
                            server_port=server_port,
                            num_screenshots=num_screenshots,
                            window_size=window_size,
                            window_stride=window_stride,
                            score_threshold=score_threshold,
                            log_dir=job_log_dir,
                            console=console,
                            temperature=temperature,
                            max_tokens=max_tokens,
                            adapter=adapter,
                        )
                    )
                except Exception as exc:
                    explore_runs.append(
                        _failed_exploration_result(
                            seed=job["seed"],
                            goal_name=job["goal_name"],
                            run_dir=job_log_dir,
                            exc=exc,
                        )
                    )
        else:
            raise ValueError("Either qcow2_path or vm_ip must be provided for split-seed pipeline")

        n_ok = sum(1 for r in explore_runs if not r.get("stage_error"))
        n_fail = len(explore_runs) - n_ok
        total_tools = sum(len(r.get("tool_candidates", [])) for r in explore_runs)
        logger.info(f"[pipeline] Stage 1 DONE [{_elapsed()}] — {n_ok}/{len(explore_runs)} jobs OK, {n_fail} failed, {total_tools} raw tools")
        console.print(f"\n  [green]✓ Exploration complete[/green]: {n_ok} succeeded, {n_fail} failed, {total_tools} raw tool candidates\n")

        _save_stage(run_dir, "step3_explore_runs_summary.json", [
            {
                "seed_id": run["seed_id"],
                "goal_name": run["goal_name"],
                "tool_candidates": len(run.get("tool_candidates", [])),
                "filtered_tools": len(run.get("filtered_tools", [])),
                "run_dir": run.get("run_dir", ""),
                "stage_error": run.get("stage_error", ""),
            }
            for run in explore_runs
        ])

        # Save support context for resume — contains the data that
        # _build_chain_support_context needs to provide evidence to task synthesis.
        _save_stage(run_dir, "step3_explore_support_context.json", [
            {
                "seed_id": run.get("seed_id", ""),
                "goal_name": run.get("goal_name", ""),
                "run_dir": run.get("run_dir", ""),
                "filtered_tools": run.get("filtered_tools", []),
                "tool_candidates": run.get("tool_candidates", []),
                "action_history": run.get("action_history", []),
                "screenshot_paths": _saved_screenshot_paths(
                    str(Path(run["run_dir"]) / "screenshots") if run.get("run_dir") else None,
                    len(run.get("image_data_urls", [])),
                ),
            }
            for run in explore_runs
            if not run.get("stage_error")
        ])

        # ── Stage 2: Global Tool Pool ──────────────────────────────────────────
        console.rule("[bold blue]Stage 2/4 — Global Tool Pool")
        scored_tools, filtered_tools, tool_pool = _aggregate_global_tool_pool(
            explore_runs=explore_runs,
            model_name=model_name,
            api_key=api_key,
            base_url=base_url,
            score_threshold=score_threshold,
            max_tokens=max_tokens,
            run_dir=run_dir,
            console=console,
            adapter=adapter,
        )
        tool_pool = _enrich_tool_pool(tool_pool, filtered_tools)
        _save_stage(run_dir, "step3_explore_global_tool_pool.json", tool_pool)
        logger.info(f"[pipeline] Stage 2 DONE [{_elapsed()}] — {len(scored_tools)} scored, {len(filtered_tools)} filtered, {len(tool_pool)} in pool")
        console.print(f"\n  [green]✓ Tool pool[/green]: {len(tool_pool)} unique tools (from {len(scored_tools)} scored)\n")

    if explore_only:
        summary = {
            "explore_runs": len(explore_runs),
            "explore_failures": sum(1 for run in explore_runs if run.get("stage_error")),
            "scored_tools": len(scored_tools),
            "filtered_tools": len(filtered_tools),
            "tool_pool": len(tool_pool),
            "candidate_tool_chains": 0,
            "synthesized_tasks": 0,
            "materialized_tasks": 0,
            "generation_failures": 0,
        }
        _save_stage(run_dir, "step6_summary.json", summary)
        _save_stage(run_dir, "step7_summary.json", summary)
        console.rule("[bold green]Explore Complete")
        console.print(f"  Total time:     {_elapsed()}")
        console.print(f"  Explore runs:   {summary['explore_runs']} (failures: {summary['explore_failures']})")
        console.print(f"  Tool pool:      {len(tool_pool)} tools")
        console.print(f"  Run dir:        {run_dir}\n")
        logger.info(f"[pipeline] EXPLORE COMPLETE [{_elapsed()}] — {len(tool_pool)} tools")
        return {
            "explore_runs": explore_runs,
            "scored_tools": scored_tools,
            "filtered_tools": filtered_tools,
            "tool_pool": tool_pool,
            "candidate_tool_chains": [],
            "synthesized_tasks": [],
            "agent_validation_results": [],
            "run_dir": str(run_dir) if run_dir else "",
        }

    # ── Stage 3: Chain Construction ───────────────────────────────────────
    tool_pool = _enrich_tool_pool(tool_pool, filtered_tools)

    console.rule("[bold blue]Stage 3/4 — Chain Construction")
    if resume_from_candidate_chains:
        candidate_path = Path(resume_from_candidate_chains)
        if not candidate_path.exists():
            raise FileNotFoundError(f"resume_from_candidate_chains file not found: {resume_from_candidate_chains}")
        candidate_chains = json.loads(candidate_path.read_text(encoding="utf-8"))
        logger.info(f"[pipeline] RESUMED candidate chains: {len(candidate_chains)} from {candidate_path}")
        console.print(f"\n  [yellow]⟳ Resumed[/yellow]: {len(candidate_chains)} candidate chains from {candidate_path.name}\n")
    else:
        trajectory_ctx = _generate_filtered_trajectories(
            tool_pool=tool_pool,
            model_name=model_name,
            api_key=api_key,
            base_url=base_url,
            min_tools_per_chain=min_tools_per_chain,
            max_tools_per_chain=max_tools_per_chain,
            max_candidate_chains=trajectory_generation_count or max_candidate_chains,
            trajectory_threshold=trajectory_score_threshold,
            trajectory_llm_ratio=trajectory_llm_ratio,
            console=console,
            max_tokens=max_tokens,
            adapter=adapter,
        )
        candidate_chains = trajectory_ctx.get("filtered_trajectories", []) or trajectory_ctx.get("scored_trajectories", []) or trajectory_ctx.get("sampled_trajectories", [])
        if max_candidate_chains and len(candidate_chains) > max_candidate_chains:
            logger.info(
                f"[pipeline] Capping candidate chains: {len(candidate_chains)} generated → {max_candidate_chains} selected"
            )
            candidate_chains = candidate_chains[:max_candidate_chains]
        _save_stage(run_dir, "step4_trajectory_generation.json", {
            "tool_clusters": trajectory_ctx.get("tool_clusters", []),
            "sampled_trajectories": trajectory_ctx.get("sampled_trajectories", []),
            "scored_trajectories": trajectory_ctx.get("scored_trajectories", []),
            "filtered_trajectories": trajectory_ctx.get("filtered_trajectories", []),
        })
    _save_stage(run_dir, "step4_candidate_tool_chains.json", candidate_chains)
    logger.info(
        f"[pipeline] Stage 3 DONE [{_elapsed()}] — {len(candidate_chains)} candidate chains "
        f"(tools={min_tools_per_chain}-{max_tools_per_chain})"
    )
    console.print(f"\n  [green]✓ Chains[/green]: {len(candidate_chains)} candidate tool chains\n")

    # ── Stage 4: Setup Seed Synthesis ─────────────────────────────────────
    console.rule("[bold blue]Stage 4/4 — Task Synthesis")
    synthesized: list[dict[str, Any]] = []
    output_root = Path(output_dir) if output_dir else None
    if output_root:
        output_root.mkdir(parents=True, exist_ok=True)

    # ── Step 4a: Distribute chains to seeds (family-balanced) ──
    chains_per_seed = tasks_per_seed if tasks_per_seed else 5
    distributed = _distribute_chains_to_seeds(
        candidate_chains,
        len(setup_seeds),
        chains_per_seed=chains_per_seed,
        console=console,
    )
    distributed = _filter_distributed_chains_for_seeds(
        distributed,
        candidate_chains,
        setup_seeds,
        chains_per_seed=chains_per_seed,
        adapter=adapter,
        console=console,
    )
    selected_chains_by_seed: list[dict[str, Any]] = []
    seed_priors: dict[str, dict[str, Any]] = {}
    for seed_idx, seed in enumerate(setup_seeds):
        # Enrich seed.metadata with introspection results (titles, authors, etc.)
        # so that build_metadata_semantic_prior and the synthesis prompt have
        # concrete content to reference instead of just filename/tags.
        if not seed.metadata.get("sample_titles"):
            introspection_dir = run_dir / "introspection" if run_dir else Path("/tmp/introspection")
            try:
                intro_meta = introspect_seed(seed, introspection_dir, adapter=adapter)
                seed.metadata.update(intro_meta)
            except Exception as exc:
                logger.warning(f"[pipeline] introspect_seed failed for {seed.seed_id}: {exc}")
        seed_prior = build_metadata_semantic_prior(seed)
        seed_priors[seed.seed_id] = seed_prior
        selected_chains_by_seed.append({
            "seed_id": seed.seed_id,
            "selected_chain_records": distributed[seed_idx],
            "selected_tool_chains": [record.get("tools", []) for record in distributed[seed_idx]],
        })

    # ── Step 4b: Task synthesis per seed per chain ──
    synthesis_jobs: list[dict[str, Any]] = []
    for entry in selected_chains_by_seed:
        seed_id = entry["seed_id"]
        seed = next(s for s in setup_seeds if s.seed_id == seed_id)
        seed_prior = seed_priors[seed_id]
        selected_records = entry.get("selected_chain_records", [])
        selected_chains = entry["selected_tool_chains"]
        for chain_idx, tool_chain in enumerate(selected_chains, 1):
            selected_record = selected_records[chain_idx - 1] if chain_idx - 1 < len(selected_records) else {}
            synthesis_jobs.append({
                "job_index": len(synthesis_jobs),
                "seed": seed,
                "seed_id": seed.seed_id,
                "chain_index": chain_idx,
                "tool_chain": tool_chain,
                "seed_semantic_prior": seed_prior,
                "selected_record": selected_record,
            })

    def _synthesize_one(job: dict[str, Any]) -> dict[str, Any]:
        seed = job["seed"]
        seed_id = job["seed_id"]
        chain_idx = job["chain_index"]
        tool_chain = job["tool_chain"]
        selected_record = job.get("selected_record", {})
        seed_prior = job["seed_semantic_prior"]
        chain_names = [t.get("name", "?") for t in tool_chain]
        console.print(f"  [dim]{seed_id} Chain {chain_idx}: {' → '.join(chain_names)}[/dim]")

        # Tool-chain cleanup is intentionally disabled.
        # The current LLM cleanup step can invent CLI commands too early, which
        # then pollute task_guidance. Use the selected chain directly instead.
        support_ctx = _build_chain_support_context(
            tool_chain,
            explore_runs,
            max_images=task_support_max_images,
            max_actions=task_support_max_actions,
            adapter=adapter,
            current_seed_id=seed.seed_id,
        )
        result = run_task_package_for_seed(
            seed=seed,
            tool_chain=tool_chain,
            model_name=model_name,
            base_url=base_url or "",
            api_key=api_key,
            adapter=adapter,
            app_description=app_description,
            exploration_reasoning=support_ctx.get("exploration_reasoning", ""),
            image_data_urls=support_ctx.get("image_data_urls", []),
            seed_semantic_summary=seed_prior,
            support_runs=support_ctx.get("support_runs", []),
            console=console,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        task_package = result.get("task_package", {})
        task_package_errors = result.get("task_package_errors", [])
        task_package_warnings = result.get("task_package_warnings", [])
        if output_root and task_package:
            task_dir = materialize_task_package(
                task_package,
                seed,
                output_root / seed.seed_id,
                task_slug=f"chain_{chain_idx:02d}",
                adapter=adapter,
            )
            task_dir_str = str(task_dir)
        else:
            task_dir_str = ""
        return {
            "seed_id": seed.seed_id,
            "chain_index": chain_idx,
            "source_chain_index": selected_record.get("chain_index"),
            "source_chain_score": selected_record.get("score"),
            "source_chain_reason": selected_record.get("reason", ""),
            "source_chain_task_hint": selected_record.get("task_hint", ""),
            "tool_chain": tool_chain,
            "seed_semantic_prior": seed_prior,
            "support_runs": support_ctx.get("support_runs", []),
            "task_package": task_package,
            "task_package_errors": task_package_errors,
            "task_package_warnings": task_package_warnings,
            "_raw_task_package_synthesis": result.get("_raw_task_package_synthesis", ""),
            "task_dir": task_dir_str,
        }

    synthesis_parallel = max_parallel_synthesis_jobs or 1
    if synthesis_parallel > 1 and len(synthesis_jobs) > 1:
        logger.info(f"[pipeline] Step 4b: synthesizing {len(synthesis_jobs)} tasks with {synthesis_parallel} workers")
        synthesized_results: list[dict[str, Any] | None] = [None] * len(synthesis_jobs)
        with ThreadPoolExecutor(max_workers=synthesis_parallel) as executor:
            future_to_index = {
                executor.submit(_synthesize_one, job): job["job_index"]
                for job in synthesis_jobs
            }
            completed = 0
            for future in as_completed(future_to_index):
                job_index = future_to_index[future]
                synthesized_results[job_index] = future.result()
                completed += 1
                if completed % 10 == 0 or completed == len(synthesis_jobs):
                    partial = [item for item in synthesized_results if item is not None]
                    _save_stage(run_dir, "step5_setup_seed_task_packages.partial.json", partial)
                    logger.info(f"[pipeline] Task synthesis progress: {completed}/{len(synthesis_jobs)}")
        synthesized = [item for item in synthesized_results if item is not None]
    else:
        for job in synthesis_jobs:
            synthesized.append(_synthesize_one(job))

    _save_stage(run_dir, "step4_seed_conditioned_chain_selection.json", selected_chains_by_seed)
    _save_stage(run_dir, "step5_setup_seed_task_packages.json", synthesized)

    # ── step 5.5: CLI planning (optional) ──
    if enable_cli_planning:
        from task_weave.synthesis.synthesize.cli_planning import CLIPlanningStep

        cli_planning_step = CLIPlanningStep()
        for task_item in synthesized:
            pkg = task_item.get("task_package", {})
            if not pkg or task_item.get("task_package_errors"):
                continue
            seed_id = task_item.get("seed_id", "")
            matching_seeds = [s for s in setup_seeds if s.seed_id == seed_id]
            current_seed = matching_seeds[0] if matching_seeds else None
            # Get bpy reference from adapter
            bpy_reference = ""
            if adapter and hasattr(adapter, "get_bpy_reference"):
                bpy_reference = adapter.get_bpy_reference()
            if not bpy_reference:
                continue
            try:
                planning_ctx = cli_planning_step.run(
                    {
                        "task_package": pkg,
                        "tool_chain": task_item.get("tool_chain", []),
                        "seed_record": current_seed,
                        "bpy_reference": bpy_reference,
                    },
                    model_name, base_url, api_key, console,
                    temperature=0.3, max_tokens=max_tokens,
                )
                if planning_ctx.get("cli_enhanced_guidance"):
                    pkg["task_guidance"] = planning_ctx["cli_enhanced_guidance"]
                if planning_ctx.get("cli_steps"):
                    pkg["cli_steps"] = planning_ctx["cli_steps"]
                task_dir = task_item.get("task_dir", "")
                if task_dir:
                    task_pkg_path = Path(task_dir) / "task_package.json"
                    if task_pkg_path.exists():
                        task_pkg_path.write_text(json.dumps(pkg, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as exc:
                console.print(f"[yellow]CLI planning failed: {exc}[/yellow]")

    # ── Step 5b: Setup Verification (optional) ────────────────────────────
    if enable_setup_verification and qcow2_path:
        console.rule("[bold blue]Setup Verification")
        logger.info(f"[pipeline] Step 5b: verifying {len(synthesized)} task(s) with setup review agent")

        from synthesis.capture import _allocate_ports, _remove_container, _start_container, _wait_vm_ready
        from synthesis.agent_base import VMHandle
        # Determine parallelism. Keep the previous conservative cap unless
        # verification-specific parallelism is explicitly configured.
        verify_parallel = (
            max_parallel_verification_jobs
            if max_parallel_verification_jobs
            else min(max_parallel_explore_jobs or 1, 3)
        )

        # Pre-filter tasks that need VM verification
        tasks_to_verify: list[tuple[int, dict[str, Any]]] = []
        verification_results: list[dict[str, Any]] = [None] * len(synthesized)  # type: ignore
        for idx, task_item in enumerate(synthesized):
            pkg = task_item.get("task_package", {})
            if not pkg or task_item.get("task_package_errors"):
                verification_results[idx] = {"skipped": True, "reason": "no_package_or_errors"}
                continue

            # Static check first (no VM needed)
            static_result = verify_static(pkg)
            if static_result.static_errors:
                task_item["setup_verification"] = static_result.to_dict()
                verification_results[idx] = static_result.to_dict()
                logger.warning(f"[setup_verifier] {task_item['seed_id']} chain_{task_item['chain_index']} STATIC FAIL: {static_result.static_errors}")
                continue

            tasks_to_verify.append((idx, task_item))

        def _verify_one(idx: int, task_item: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            """Run VM-based verification for a single task."""
            pkg = task_item["task_package"]
            seed_id = task_item["seed_id"]
            matching_seeds = [s for s in setup_seeds if s.seed_id == seed_id]
            if not matching_seeds:
                return idx, {"skipped": True, "reason": "seed_not_found"}
            seed = matching_seeds[0]

            container = None
            try:
                from datetime import datetime
                ports = _allocate_ports(5000, 1)
                vnc_ports = _allocate_ports(8006, 1)
                cdp_ports = _allocate_ports(9222, 1)
                web_ports = _allocate_ports(8080, 1)
                container = _start_container(
                    qcow2_path,
                    f"file_based_verify_{seed_id}_{datetime.now().strftime('%H%M%S%f')[:12]}",
                    ports[0], vnc_ports[0], cdp_ports[0], web_ports[0],
                )
                if not _wait_vm_ready(ports[0], explore_vm_ready_timeout):
                    raise RuntimeError(f"VM not ready on port {ports[0]}")

                vm = VMHandle(vm_ip="localhost", server_port=ports[0])
                review_log_dir = str(run_dir / f"setup_verification/{seed_id}_chain_{task_item['chain_index']:02d}") if run_dir else None
                review_result = run_setup_review(
                    task_package=pkg,
                    seed=seed,
                    vm=vm,
                    model_name=model_name,
                    api_key=api_key,
                    base_url=base_url,
                    max_steps=8,
                    log_dir=review_log_dir,
                    console=console,
                    adapter=adapter,
                )
                task_item["setup_verification"] = review_result.to_dict()

                # Auto-apply revision if suggested
                if review_result.status == "needs_revision" and review_result.revised_instruction:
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
                    logger.info(f"[setup_verifier] {seed_id} chain_{task_item['chain_index']}: applied instruction revision")

                logger.info(f"[setup_verifier] {seed_id} chain_{task_item['chain_index']}: {review_result.status}")
                return idx, review_result.to_dict()
            except Exception as exc:
                logger.warning(f"[setup_verifier] {seed_id} chain_{task_item['chain_index']} error: {exc}")
                return idx, {"error": str(exc)}
            finally:
                if container is not None:
                    _remove_container(container)

        # Run verifications in parallel
        logger.info(f"[pipeline] Step 5b: running {len(tasks_to_verify)} VM verifications with parallelism={verify_parallel}")
        with ThreadPoolExecutor(max_workers=verify_parallel) as executor:
            futures = {}
            for i, (idx, task_item) in enumerate(tasks_to_verify):
                # Stagger container starts to avoid port conflicts
                if i > 0:
                    time.sleep(5)
                future = executor.submit(_verify_one, idx, task_item)
                futures[future] = (idx, task_item)

            for future in as_completed(futures):
                idx, result_dict = future.result()
                verification_results[idx] = result_dict

        # Fill any remaining None slots
        for i in range(len(verification_results)):
            if verification_results[i] is None:
                verification_results[i] = {"skipped": True, "reason": "unknown"}

        _save_stage(run_dir, "step5b_setup_verification.json", verification_results)
        n_pass = sum(1 for v in verification_results if v.get("status") == "pass")
        n_revision = sum(1 for v in verification_results if v.get("status") == "needs_revision")
        n_fail = sum(1 for v in verification_results if v.get("status") == "fail")
        logger.info(f"[pipeline] Step 5b DONE [{_elapsed()}] — pass={n_pass}, revised={n_revision}, fail={n_fail}")

    agent_validation_results: list[dict[str, Any]] = []
    if enable_agent_validation:
        if not (validation_qcow2_path or validation_vm_ip):
            raise ValueError("Agent validation requires validation_qcow2_path or validation_vm_ip")
        from task_weave.synthesis.infra.agent_validator import validate_synthesized_tasks_with_agent
        validation_dir = validation_output_dir or str((run_dir or Path(log_dir or ".")).resolve() / "agent_validation")
        console.rule("[bold blue]Agent Validation")
        agent_validation_results = validate_synthesized_tasks_with_agent(
            synthesized_tasks=synthesized,
            model_name=model_name,
            api_key=api_key,
            base_url=base_url or "",
            output_dir=validation_dir,
            console=console,
            max_steps=validation_max_steps,
            sleep_after_step=validation_sleep_after_step,
            validation_vm_ip=validation_vm_ip,
            validation_server_port=validation_server_port,
            validation_chromium_port=validation_chromium_port,
            validation_vnc_port=validation_vnc_port,
            validation_web_port=validation_web_port,
            validation_qcow2_path=validation_qcow2_path,
        )
        _save_stage(run_dir, "step6_agent_validation.json", agent_validation_results)
    result = {
        "explore_runs": explore_runs,
        "scored_tools": scored_tools,
        "filtered_tools": filtered_tools,
        "tool_pool": tool_pool,
        "candidate_tool_chains": candidate_chains,
        "synthesized_tasks": synthesized,
        "agent_validation_results": agent_validation_results,
        "run_dir": str(run_dir) if run_dir else "",
    }
    summary = {
        "explore_runs": len(explore_runs),
        "explore_failures": sum(1 for run in explore_runs if run.get("stage_error")),
        "tool_pool": len(tool_pool),
        "candidate_tool_chains": len(candidate_chains),
        "synthesized_tasks": len(synthesized),
        "materialized_tasks": sum(1 for item in synthesized if item.get("task_dir")),
        "warning_tasks": sum(1 for item in synthesized if item.get("task_package_warnings")),
        "generation_failures": sum(1 for item in synthesized if item.get("task_package_errors")),
    }
    if agent_validation_results:
        scored = [x for x in agent_validation_results if isinstance(x.get("score"), (int, float))]
        summary["agent_validated_tasks"] = len(agent_validation_results)
        summary["agent_validation_passes"] = sum(1 for x in scored if float(x.get("score", 0.0)) >= 1.0)
        summary["agent_validation_avg_score"] = (
            sum(float(x.get("score", 0.0)) for x in scored) / len(scored)
            if scored else 0.0
        )
    _save_stage(run_dir, "step6_summary.json", summary)
    _save_stage(run_dir, "step7_summary.json", summary)
    _save_stage(run_dir, "step_index.json", {
        "step0": "Per-explore-run seed capture metadata, prompt context, screenshots, and action history.",
        "step0b": "Per-explore-run semantic summary input and output for the loaded seed asset.",
        "step1": "Per-explore-run tool fabrication output from screenshot windows.",
        "step2": "Per-explore-run tool scoring and filtering.",
        "step3": "Cross-run aggregation across all explore jobs, including summaries and the global tool pool.",
        "step4": "Candidate tool chains built from the deduplicated global tool pool.",
        "step4b": "Per-setup-seed chain selection from the global candidate tool chains.",
        "step5": "Setup-seed task packages synthesized from candidate tool chains plus supporting explore evidence.",
        "step6": "Optional real-agent rollout validation for synthesized tasks.",
        "step7": "Top-level run summary counts.",
    })

    # ── Done ──────────────────────────────────────────────────────────────
    n_tasks = summary["synthesized_tasks"]
    n_materialized = summary["materialized_tasks"]
    n_failures = summary["generation_failures"]
    console.rule("[bold green]Pipeline Complete")
    console.print(f"  Total time:     {_elapsed()}")
    console.print(f"  Tasks produced: {n_materialized}/{n_tasks} (failures: {n_failures})")
    console.print(f"  Tool pool:      {len(tool_pool)} tools")
    console.print(f"  Chains tried:   {len(candidate_chains)}")
    console.print(f"  Run dir:        {run_dir}\n")
    logger.info(f"[pipeline] COMPLETE [{_elapsed()}] — {n_materialized} tasks materialized, {n_failures} failures")

    return result
