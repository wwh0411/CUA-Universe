"""Chain construction, support context, and global tool pool utilities."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from loguru import logger
from rich.console import Console

from synthesis.steps.trajectory import TrajectoryStep
from synthesis.steps.tool_deduplication import ToolDeduplicationStep
from synthesis.steps.tool_filter import ToolFilterStep
from task_weave.synthesis.runners.run import _save_stage
from task_weave.synthesis.seed_manifest import SeedRecord
from task_weave.synthesis.transform.chain_selection import ChainSelectionStep


def _clean_action_text(text: str) -> str:
    cleaned = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    cleaned = re.sub(r"</?think>", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"##\s*Code:.*", "", cleaned, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _sample_evenly(items: list[Any], limit: int | None) -> list[Any]:
    if limit is None or len(items) <= limit:
        return list(items)
    if limit <= 0:
        return []
    if limit == 1:
        return [items[0]]
    last = len(items) - 1
    indices = sorted({round(i * last / (limit - 1)) for i in range(limit)})
    return [items[idx] for idx in indices]


def _normalize_tool_candidates(
    tools: list[dict[str, Any]],
    adapter: Any | None,
) -> list[dict[str, Any]]:
    if not adapter:
        return list(tools)
    normalized: list[dict[str, Any]] = []
    for tool in tools:
        normalized.append(adapter.normalize_tool_candidate(tool))
    return normalized


def _aggregate_global_tool_pool(
    *,
    explore_runs: list[dict[str, Any]],
    model_name: str,
    api_key: str,
    base_url: str | None,
    score_threshold: float,
    max_tokens: int,
    run_dir: Path | None,
    console: Console,
    adapter: Any | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    all_candidates = [
        {
            "name": t.get("name", ""),
            "description": t.get("description", ""),
            "rationale": t.get("rationale", ""),
            "goal_name": t.get("goal_name", ""),
            "seed_id": t.get("seed_id", ""),
        }
        for run in explore_runs
        for t in run.get("tool_candidates", [])
    ]
    all_candidates = _normalize_tool_candidates(all_candidates, adapter)
    _save_stage(run_dir, "step3_explore_all_tool_candidates.json", all_candidates)

    filter_step = ToolFilterStep()
    if all_candidates:
        filter_ctx = filter_step.run(
            {
                "tool_candidates": all_candidates,
                "score_threshold": score_threshold,
            },
            model_name,
            base_url,
            api_key,
            console,
            temperature=0.3,
            max_tokens=max_tokens,
        )
        scored_tools = _normalize_tool_candidates(filter_ctx.get("scored_tools", []), adapter)
        filtered_tools = _normalize_tool_candidates(filter_ctx.get("filtered_tools", []), adapter)
    else:
        scored_tools = []
        filtered_tools = []
    _save_stage(run_dir, "step3_explore_global_tool_filter.json", {
        "scored_tools": scored_tools,
        "filtered_tools": filtered_tools,
    })

    # Inject CLI registry tools so LLM dedup can merge GUI/CLI duplicates
    cli_registry = adapter.get_cli_registry() if adapter else []
    cli_as_filtered = [
        adapter.normalize_tool_candidate({
            "name": t["name"],
            "description": t["description"],
            "usage": t.get("usage", ""),
            "rationale": "Fixed CLI tool from registry",
            "goal_name": "",
            "seed_id": "",
        })
        for t in cli_registry
    ]
    filtered_with_cli = filtered_tools + cli_as_filtered

    # Build GUI whitelist from adapter if available
    gui_whitelist = []
    if adapter and hasattr(adapter, 'get_gui_whitelist'):
        gui_whitelist = adapter.get_gui_whitelist()

    dedup_step = ToolDeduplicationStep()
    if filtered_with_cli:
        dedup_ctx = dedup_step.run(
            {"filtered_tools": filtered_with_cli, "gui_whitelist": gui_whitelist},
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
    tool_pool = _normalize_tool_candidates(tool_pool, adapter)
    if adapter:
        tool_pool = adapter.finalize_tool_pool(tool_pool)
    _save_stage(run_dir, "step3_explore_global_tool_pool.json", tool_pool)
    return scored_tools, filtered_tools, tool_pool


def _generate_filtered_trajectories(
    *,
    tool_pool: list[dict[str, Any]],
    model_name: str,
    api_key: str,
    base_url: str | None,
    min_tools_per_chain: int,
    max_tools_per_chain: int,
    max_candidate_chains: int,
    trajectory_threshold: float = 6.0,
    trajectory_llm_ratio: float = 0.6,
    console: Console,
    max_tokens: int,
    adapter: Any | None = None,
) -> dict[str, Any]:
    step = TrajectoryStep()
    seeded_trajectories = []
    if adapter and hasattr(adapter, "get_seeded_trajectories"):
        seeded_trajectories = adapter.get_seeded_trajectories(tool_pool)
    ctx = step.run(
        {
            "tool_pool": tool_pool,
            "num_trajectories": max_candidate_chains,
            "trajectory_min_tools": min_tools_per_chain,
            "trajectory_max_tools": max_tools_per_chain,
            "trajectory_threshold": trajectory_threshold,
            "trajectory_llm_ratio": trajectory_llm_ratio,
            "trajectory_seed": 0,
            "seeded_trajectories": seeded_trajectories,
        },
        model_name,
        base_url or "",
        api_key,
        console,
        temperature=0.3,
        max_tokens=max_tokens,
    )
    return ctx


def _build_chain_support_context(
    chain: list[dict[str, Any]],
    explore_runs: list[dict[str, Any]],
    *,
    max_images: int | None = None,
    max_actions: int | None = None,
    adapter: Any | None = None,
    current_seed_id: str | None = None,
) -> dict[str, Any]:
    wanted_goals = {goal for tool in chain for goal in tool.get("goal_hints", [])}
    wanted_names: set[str] = set()
    for tool in chain:
        for name in (tool.get("merged_from", []) or [tool.get("name", "")]):
            if not name:
                continue
            wanted_names.add(name)
            if adapter:
                wanted_names.add(adapter.canonicalize_tool_name(name))
        for alias in tool.get("aliases", []) or []:
            if alias:
                wanted_names.add(alias)
                if adapter:
                    wanted_names.add(adapter.canonicalize_tool_name(alias))
    selected_runs = []
    for run in explore_runs:
        run_goal = str(run.get("goal_name", "") or "")
        run_tool_names = {
            adapter.canonicalize_tool_name(t.get("name", "")) if adapter else t.get("name", "")
            for t in run.get("filtered_tools", []) + run.get("tool_candidates", [])
            if t.get("name")
        }
        if run_goal in wanted_goals or (wanted_names and run_tool_names.intersection(wanted_names)):
            selected_runs.append(run)

    # Prefer same-seed evidence to avoid cross-seed hallucination
    # (e.g. injecting focus-template artifacts into a notebook-template task).
    if current_seed_id:
        same_seed = [r for r in selected_runs if r.get("seed_id") == current_seed_id]
        if same_seed:
            selected_runs = same_seed

    all_image_data_urls: list[str] = []
    reasoning_lines: list[str] = []
    all_action_lines: list[str] = []
    support_runs: list[dict[str, Any]] = []
    for run in selected_runs:
        support_runs.append({
            "seed_id": run.get("seed_id", ""),
            "goal_name": run.get("goal_name", ""),
            "filtered_tools": [tool.get("name", "") for tool in run.get("filtered_tools", [])[:6]],
        })
        for url in run.get("image_data_urls", []):
            all_image_data_urls.append(url)
        for entry in run.get("action_history", []):
            text = str(entry.get("action", "") or "").strip()
            if text:
                cleaned = _clean_action_text(text)
                if cleaned:
                    all_action_lines.append(f"{run.get('goal_name', '')}: {cleaned}")

    image_data_urls = _sample_evenly(all_image_data_urls, max_images)
    action_lines = _sample_evenly(all_action_lines, max_actions)
    if action_lines:
        reasoning_lines.append("Supporting exploration actions:")
        reasoning_lines.extend(f"- {line}" for line in action_lines)
    return {
        "image_data_urls": image_data_urls,
        "exploration_reasoning": "\n".join(reasoning_lines),
        "support_runs": support_runs,
    }


def _select_seed_chains_with_llm(
    *,
    seed: SeedRecord,
    seed_prior: dict[str, Any],
    candidate_chains: list[dict[str, Any]],
    chain_score_threshold: float = 7.0,
    model_name: str,
    api_key: str,
    base_url: str | None,
    app_description: str,
    console: Console,
    max_tokens: int,
) -> tuple[list[list[dict[str, Any]]], dict[str, Any]]:
    step = ChainSelectionStep()
    ctx = step.run(
        {
            "seed_record": seed,
            "seed_semantic_summary": seed_prior,
            "candidate_chains": candidate_chains,
            "app_description": app_description,
        },
        model_name,
        base_url,
        api_key,
        console,
        temperature=0.2,
        max_tokens=max_tokens,
    )
    selected_meta = ctx.get("selected_chain_indices", [])
    selected: list[list[dict[str, Any]]] = []
    selected_records: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in sorted(selected_meta, key=lambda x: -int(x.get("score", 0) or 0)):
        score = int(item.get("score", 0) or 0)
        if score < chain_score_threshold:
            continue
        idx = int(item.get("chain_index", 0))
        if idx <= 0 or idx > len(candidate_chains) or idx in seen:
            continue
        chain_obj = candidate_chains[idx - 1]
        tools = list(chain_obj.get("tools", []))
        selected.append(tools)
        selected_records.append({
            "chain_index": idx,
            "score": score,
            "reason": str(item.get("reason", "") or ""),
            "task_hint": str(chain_obj.get("task_hint", "") or ""),
            "tools": tools,
        })
        seen.add(idx)
    return selected, {
        "seed_id": seed.seed_id,
        "llm_selected": selected_meta,
        "selected_chain_records": selected_records,
        "chain_selection_errors": ctx.get("chain_selection_errors", []),
        "raw_chain_selection": ctx.get("raw_chain_selection", ""),
    }


# ---------------------------------------------------------------------------
# Family-diverse chain distribution
# ---------------------------------------------------------------------------

def _infer_tool_family(tool_name: str) -> str:
    """Extract family from tool name.

    Uses the first two segments for app-prefixed names (drawio_shape_add → drawio_shape),
    and the first segment otherwise (material_create → material).
    """
    parts = tool_name.split("_")
    if len(parts) >= 3 and parts[0] in ("drawio", "gimp", "inkscape", "kdenlive", "libreoffice", "zotero"):
        return f"{parts[0]}_{parts[1]}"
    return parts[0] if len(parts) >= 2 else tool_name


def _get_chain_families(chain: list[dict[str, Any]]) -> set[str]:
    """Get the set of families a chain's tools belong to."""
    return {_infer_tool_family(t.get("name", "")) for t in chain if t.get("name")}


def _get_chain_primary_family(chain: dict[str, Any]) -> str:
    """Get the primary (first tool's) family for a chain."""
    tools = chain.get("tools", [])
    if tools:
        return _infer_tool_family(tools[0].get("name", ""))
    return ""


def _distribute_chains_to_seeds(
    candidate_chains: list[dict[str, Any]],
    num_seeds: int,
    *,
    chains_per_seed: int = 5,
    console: Console | None = None,
) -> list[list[dict[str, Any]]]:
    """Distribute candidate chains across seeds with global usage balancing.

    Uses a global usage counter so that chains are spread as evenly as possible
    across seeds. Each seed still gets family diversity, but a chain that has
    already been assigned to other seeds is deprioritized. Within a single seed,
    no chain is repeated.

    Deterministic, no LLM calls, no scoring bias.
    """
    if not candidate_chains or num_seeds <= 0:
        return [[] for _ in range(num_seeds)]

    seed_chains: list[list[dict[str, Any]]] = [[] for _ in range(num_seeds)]
    if chains_per_seed <= 0:
        return seed_chains

    # Index chains by primary family, preserving order within each group
    from collections import Counter, defaultdict
    family_buckets: dict[str, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for chain_index, chain in enumerate(candidate_chains, 1):
        tools = list(chain.get("tools", []))
        if not tools:
            continue
        family = _get_chain_primary_family(chain)
        family_buckets[family].append((chain_index, chain))

    # Ordered list of families (by first appearance)
    family_order: list[str] = []
    for chain in candidate_chains:
        f = _get_chain_primary_family(chain)
        if f and f not in family_order:
            family_order.append(f)

    # Global usage counter — tracks how many seeds each chain has been assigned to
    global_usage: Counter = Counter()
    # Compute ideal max reuse: ceil(total_slots / num_candidates)
    total_slots = num_seeds * chains_per_seed
    num_candidates = sum(1 for c in candidate_chains if c.get("tools"))
    ideal_max_reuse = (total_slots + num_candidates - 1) // num_candidates if num_candidates else 1

    def _pick_least_used(bucket: list[tuple[int, dict[str, Any]]],
                         used_by_this_seed: set[int],
                         seed_idx: int) -> tuple[int, dict[str, Any]] | None:
        """Pick the chain from bucket with lowest global usage, not yet used by this seed.
        Skip chains that have already hit ideal_max_reuse if alternatives exist.
        Ties broken by offset rotation based on seed_idx for determinism."""
        candidates = [(ci, ch) for ci, ch in bucket if ci not in used_by_this_seed]
        if not candidates:
            return None
        # Prefer chains below ideal max reuse
        under_limit = [(ci, ch) for ci, ch in candidates if global_usage[ci] < ideal_max_reuse]
        pool = under_limit if under_limit else candidates
        min_usage = min(global_usage[ci] for ci, _ in pool)
        least_used = [(ci, ch) for ci, ch in pool if global_usage[ci] == min_usage]
        # Rotate among equally-used chains so different seeds pick different ones
        pick_idx = seed_idx % len(least_used)
        return least_used[pick_idx]

    def _chain_mode(chain: dict[str, Any]) -> str:
        modes = [t.get("mode", "") for t in chain.get("tools", [])]
        has_gui = "gui" in modes
        has_cli = "cli" in modes
        if has_gui and has_cli:
            return "mixed"
        elif has_gui:
            return "gui"
        else:
            return "cli"

    for seed_idx in range(num_seeds):
        covered_families: set[str] = set()
        used_chain_indices: set[int] = set()

        # Pass 1: one chain per family (maximize diversity), prefer least globally used
        # Rotate family order per seed so different seeds prioritize different families
        rotated_families = family_order[seed_idx:] + family_order[:seed_idx]
        for family in rotated_families:
            if len(seed_chains[seed_idx]) >= chains_per_seed:
                break
            if family in covered_families:
                continue
            bucket = family_buckets[family]
            pick = _pick_least_used(bucket, used_chain_indices, seed_idx)
            if pick is None:
                continue
            # Skip this family if the best candidate already hit ideal_max_reuse
            # and there are other families with less-used chains available
            chain_index, chain = pick
            if global_usage[chain_index] >= ideal_max_reuse:
                # Check if there are under-limit chains in other uncovered families
                has_better = False
                for other_fam in rotated_families:
                    if other_fam == family or other_fam in covered_families:
                        continue
                    other_pick = _pick_least_used(family_buckets[other_fam], used_chain_indices, seed_idx)
                    if other_pick and global_usage[other_pick[0]] < ideal_max_reuse:
                        has_better = True
                        break
                if has_better:
                    continue  # Skip this over-used family, pick a fresher one later
            chain_index, chain = pick
            tools = list(chain.get("tools", []))
            seed_chains[seed_idx].append({
                "chain_index": chain_index,
                "score": None,
                "reason": f"family_diverse ({family})",
                "task_hint": str(chain.get("task_hint", "") or ""),
                "tools": tools,
                "assignment_mode": "family_diverse",
                "seed_position": seed_idx,
            })
            used_chain_indices.add(chain_index)
            global_usage[chain_index] += 1
            covered_families.add(family)

        # Pass 1.5: mode diversity — ensure at least one mixed chain per seed
        current_modes = {_chain_mode(c) for c in seed_chains[seed_idx]}
        if "mixed" not in current_modes and len(seed_chains[seed_idx]) < chains_per_seed:
            mixed_candidates = [
                (ci, ch) for ci, ch in enumerate(candidate_chains, 1)
                if ci not in used_chain_indices and _chain_mode(ch) == "mixed"
            ]
            if mixed_candidates:
                # Pick least globally used mixed chain
                min_u = min(global_usage[ci] for ci, _ in mixed_candidates)
                least = [(ci, ch) for ci, ch in mixed_candidates if global_usage[ci] == min_u]
                chain_index, chain = least[seed_idx % len(least)]
                tools = list(chain.get("tools", []))
                seed_chains[seed_idx].append({
                    "chain_index": chain_index,
                    "score": None,
                    "reason": "mode_diverse (mixed)",
                    "task_hint": str(chain.get("task_hint", "") or ""),
                    "tools": tools,
                    "assignment_mode": "mode_diverse",
                    "seed_position": seed_idx,
                })
                used_chain_indices.add(chain_index)
                global_usage[chain_index] += 1

        # Pass 2: fill remaining slots, prefer least globally used across all families
        fill_round = 0
        while len(seed_chains[seed_idx]) < chains_per_seed:
            # Collect all available chains not yet used by this seed
            available = []
            for family in family_order:
                for chain_index, chain in family_buckets[family]:
                    if chain_index not in used_chain_indices:
                        available.append((chain_index, chain, family))
            if not available:
                break
            # Pick the one with lowest global usage
            min_usage = min(global_usage[ci] for ci, _, _ in available)
            least_used = [(ci, ch, fam) for ci, ch, fam in available if global_usage[ci] == min_usage]
            # Among ties, use (seed_idx * prime + fill_round) for better spread
            pick_idx = (seed_idx * 7 + fill_round * 3) % len(least_used)
            chain_index, chain, family = least_used[pick_idx]
            fill_round += 1
            tools = list(chain.get("tools", []))
            seed_chains[seed_idx].append({
                "chain_index": chain_index,
                "score": None,
                "reason": f"fill ({family})",
                "task_hint": str(chain.get("task_hint", "") or ""),
                "tools": tools,
                "assignment_mode": "fill",
                "seed_position": seed_idx,
            })
            used_chain_indices.add(chain_index)
            global_usage[chain_index] += 1

    if console:
        total_assigned = sum(len(sc) for sc in seed_chains)
        max_reuse = global_usage.most_common(1)[0][1] if global_usage else 0
        console.print(
            f"  [dim]Chain distribution: {total_assigned} chain-slots across {num_seeds} seeds "
            f"({len(family_order)} families, chains_per_seed={chains_per_seed}, "
            f"max_chain_reuse={max_reuse})[/dim]"
        )
        for i, sc in enumerate(seed_chains):
            fams = sorted({_get_chain_primary_family(c) for c in sc})
            console.print(f"    Seed {i+1}: {len(sc)} chains, families: {fams}")

    return seed_chains


def _filter_distributed_chains_for_seeds(
    distributed: list[list[dict[str, Any]]],
    candidate_chains: list[dict[str, Any]],
    setup_seeds: list[SeedRecord],
    *,
    chains_per_seed: int,
    adapter: Any | None = None,
    console: Console | None = None,
) -> list[list[dict[str, Any]]]:
    """Apply adapter seed/chain compatibility policy and backfill if possible."""
    if not adapter or not hasattr(adapter, "is_tool_chain_compatible_with_seed"):
        return distributed

    filtered: list[list[dict[str, Any]]] = []
    total_removed = 0
    total_backfilled = 0
    for seed_idx, seed in enumerate(setup_seeds):
        records = distributed[seed_idx] if seed_idx < len(distributed) else []
        kept: list[dict[str, Any]] = []
        used_indices: set[int] = set()
        for record in records:
            chain_index = int(record.get("chain_index", 0) or 0)
            chain_obj = {"tools": record.get("tools", [])}
            if adapter.is_tool_chain_compatible_with_seed(seed, chain_obj):
                kept.append(record)
                if chain_index:
                    used_indices.add(chain_index)
            else:
                total_removed += 1

        for chain_index, chain in enumerate(candidate_chains, 1):
            if len(kept) >= chains_per_seed:
                break
            if chain_index in used_indices:
                continue
            if not adapter.is_tool_chain_compatible_with_seed(seed, chain):
                continue
            kept.append({
                "chain_index": chain_index,
                "score": chain.get("score"),
                "reason": "seed_compatible_backfill",
                "task_hint": str(chain.get("task_hint", "") or ""),
                "tools": list(chain.get("tools", [])),
                "assignment_mode": "seed_compatible_backfill",
                "seed_position": seed_idx,
            })
            used_indices.add(chain_index)
            total_backfilled += 1
        if (
            len(kept) < chains_per_seed
            and adapter
            and hasattr(adapter, "get_seed_fallback_tool_chains")
        ):
            fallback_chains = adapter.get_seed_fallback_tool_chains(seed)
            fallback_round = 0
            while fallback_chains and len(kept) < chains_per_seed:
                fallback = fallback_chains[fallback_round % len(fallback_chains)]
                kept.append({
                    "chain_index": 100000 + fallback_round,
                    "score": fallback.get("score"),
                    "reason": "seed_fallback_chain",
                    "task_hint": str(fallback.get("task_hint", "") or ""),
                    "tools": list(fallback.get("tools", [])),
                    "assignment_mode": "seed_fallback_chain",
                    "seed_position": seed_idx,
                    "reuse_round": fallback_round,
                })
                fallback_round += 1
                total_backfilled += 1
        if (
            len(kept) < chains_per_seed
            and adapter
            and hasattr(adapter, "allow_reuse_compatible_chains")
            and adapter.allow_reuse_compatible_chains()
        ):
            compatible: list[tuple[int, dict[str, Any]]] = [
                (chain_index, chain)
                for chain_index, chain in enumerate(candidate_chains, 1)
                if adapter.is_tool_chain_compatible_with_seed(seed, chain)
            ]
            reuse_round = 0
            while compatible and len(kept) < chains_per_seed:
                chain_index, chain = compatible[reuse_round % len(compatible)]
                kept.append({
                    "chain_index": chain_index,
                    "score": chain.get("score"),
                    "reason": "seed_compatible_reuse",
                    "task_hint": str(chain.get("task_hint", "") or ""),
                    "tools": list(chain.get("tools", [])),
                    "assignment_mode": "seed_compatible_reuse",
                    "seed_position": seed_idx,
                    "reuse_round": reuse_round,
                })
                reuse_round += 1
                total_backfilled += 1
        filtered.append(kept)

    if console and (total_removed or total_backfilled):
        console.print(
            f"  [dim]Seed compatibility filter: removed {total_removed} chain-slot(s), "
            f"backfilled {total_backfilled}[/dim]"
        )
    return filtered
