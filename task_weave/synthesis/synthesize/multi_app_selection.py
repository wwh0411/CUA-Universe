"""Multi-app task candidate selection.

Select compatible single-app task pairs/triples for fusion into multi-app tasks.
"""

from __future__ import annotations

import itertools
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from loguru import logger


def select_multi_app_candidates(
    task_packages_by_app: dict[str, list[dict[str, Any]]],
    *,
    min_pairs: int = 20,
    max_pairs: int = 50,
    allow_3app: bool = False,
    diversity_targets: dict[tuple[str, ...], int] | None = None,
) -> list[tuple[dict[str, Any], ...]]:
    """Select compatible task pairs/triples from single-app task pools.

    Args:
        task_packages_by_app: {app_name: [task_packages]}
        min_pairs: Minimum number of pairs to generate
        max_pairs: Maximum number of pairs to generate
        allow_3app: Whether to allow 3-app combinations
        diversity_targets: Target counts for specific app combinations,
            e.g. {("blender", "gimp"): 5, ("gimp", "libreoffice"): 5}

    Returns:
        List of task tuples, each tuple is (task_a, task_b) or (task_a, task_b, task_c)
    """
    if diversity_targets is None:
        diversity_targets = _default_diversity_targets()

    candidates: list[tuple[dict[str, Any], ...]] = []

    # Phase 1: Generate candidates for targeted app combinations
    targeted_candidates = _generate_targeted_candidates(
        task_packages_by_app,
        diversity_targets,
    )
    candidates.extend(targeted_candidates)
    logger.info(f"Generated {len(targeted_candidates)} targeted candidates")

    # Phase 2: Fill remaining slots with diverse random pairs
    if len(candidates) < min_pairs:
        random_candidates = _generate_random_candidates(
            task_packages_by_app,
            num_needed=min_pairs - len(candidates),
            existing=candidates,
            allow_3app=allow_3app,
        )
        candidates.extend(random_candidates)
        logger.info(f"Added {len(random_candidates)} random candidates")

    # Phase 3: Diversity sampling to cap at max_pairs
    if len(candidates) > max_pairs:
        candidates = _diversity_sample(candidates, max_pairs)
        logger.info(f"Sampled down to {max_pairs} candidates")

    # Log distribution
    _log_candidate_distribution(candidates)

    return candidates


def _default_diversity_targets() -> dict[tuple[str, ...], int]:
    """Default target counts for app combinations."""
    return {
        ("blender", "gimp"): 5,
        ("gimp", "libreoffice"): 5,
        ("browser", "libreoffice"): 5,
        ("drawio", "libreoffice"): 3,
        ("zotero", "libreoffice"): 3,
        ("audacity", "browser"): 2,
        ("libreoffice_calc", "browser"): 3,
    }


def _generate_targeted_candidates(
    task_packages_by_app: dict[str, list[dict[str, Any]]],
    targets: dict[tuple[str, ...], int],
) -> list[tuple[dict[str, Any], ...]]:
    """Generate candidates for specific app combinations."""
    candidates = []

    for app_combo, target_count in targets.items():
        if len(app_combo) == 2:
            app_a, app_b = app_combo
            if app_a not in task_packages_by_app or app_b not in task_packages_by_app:
                logger.warning(f"Skipping {app_combo}: apps not in task pool")
                continue

            pairs = _find_compatible_pairs(
                task_packages_by_app[app_a],
                task_packages_by_app[app_b],
                max_pairs=target_count * 3,  # Oversample for filtering
            )

            # Sample target_count pairs
            sampled = random.sample(pairs, min(target_count, len(pairs)))
            candidates.extend(sampled)
            logger.info(f"{app_combo}: generated {len(sampled)}/{target_count} pairs")

        # TODO: 3-app combinations

    return candidates


def _find_compatible_pairs(
    tasks_a: list[dict[str, Any]],
    tasks_b: list[dict[str, Any]],
    max_pairs: int = 100,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Find compatible task pairs between two app pools."""
    pairs = []

    for task_a in tasks_a:
        for task_b in tasks_b:
            if _is_compatible_pair(task_a, task_b):
                pairs.append((task_a, task_b))
                if len(pairs) >= max_pairs:
                    return pairs

    return pairs


def _is_compatible_pair(task_a: dict[str, Any], task_b: dict[str, Any]) -> bool:
    """Check if two tasks can be combined into a multi-app task."""

    # 1. Different apps
    app_a = task_a.get("related_apps", [None])[0]
    app_b = task_b.get("related_apps", [None])[0]
    if app_a == app_b:
        return False

    # 2. No result path collision
    result_a = task_a.get("result_vm_path", "")
    result_b = task_b.get("result_vm_path", "")
    if result_a and result_b and result_a == result_b:
        logger.debug(f"Path collision: {result_a}")
        return False

    # 3. Complexity balance (avoid combining two very complex tasks)
    complexity_a = _estimate_complexity(task_a)
    complexity_b = _estimate_complexity(task_b)
    MAX_COMBINED = 20  # arbitrary threshold
    if complexity_a + complexity_b > MAX_COMBINED:
        logger.debug(f"Too complex: {complexity_a} + {complexity_b}")
        return False

    # 4. Optional: Format compatibility (for information-flow workflows)
    # Currently skip this check — let LLM decide if tasks have natural connection

    return True


def _estimate_complexity(task: dict[str, Any]) -> int:
    """Estimate task complexity (higher = more complex)."""
    complexity = 0

    # Instruction length
    instruction = task.get("instruction", "")
    complexity += len(instruction.split()) // 10

    # Tool chain length
    tools = task.get("tool_chain", [])
    complexity += len(tools)

    # Task guidance length
    guidance = task.get("task_guidance", "")
    complexity += len(guidance.split()) // 20

    return complexity


def _generate_random_candidates(
    task_packages_by_app: dict[str, list[dict[str, Any]]],
    num_needed: int,
    existing: list[tuple[dict[str, Any], ...]],
    allow_3app: bool = False,
) -> list[tuple[dict[str, Any], ...]]:
    """Generate random compatible pairs to fill remaining slots."""
    candidates = []
    existing_ids = {
        tuple(t["id"] for t in combo)
        for combo in existing
    }

    apps = list(task_packages_by_app.keys())
    max_attempts = num_needed * 10
    attempts = 0

    while len(candidates) < num_needed and attempts < max_attempts:
        attempts += 1

        # Pick 2 random apps
        app_a, app_b = random.sample(apps, 2)

        # Pick random tasks
        task_a = random.choice(task_packages_by_app[app_a])
        task_b = random.choice(task_packages_by_app[app_b])

        # Check compatibility and uniqueness
        combo_id = (task_a["id"], task_b["id"])
        if combo_id in existing_ids:
            continue

        if _is_compatible_pair(task_a, task_b):
            candidates.append((task_a, task_b))
            existing_ids.add(combo_id)

    if len(candidates) < num_needed:
        logger.warning(f"Only generated {len(candidates)}/{num_needed} random pairs")

    return candidates


def _diversity_sample(
    candidates: list[tuple[dict[str, Any], ...]],
    target: int,
) -> list[tuple[dict[str, Any], ...]]:
    """Sample candidates to maximize app combination diversity."""

    # Count app combinations
    combo_count: Counter[tuple[str, ...]] = Counter()
    for combo in candidates:
        apps = tuple(sorted(t["related_apps"][0] for t in combo))
        combo_count[apps] += 1

    # Stratified sampling: try to balance app combinations
    sampled = []
    remaining = list(candidates)
    random.shuffle(remaining)

    # First pass: one from each unique combo
    seen_combos = set()
    for candidate in remaining:
        apps = tuple(sorted(t["related_apps"][0] for t in candidate))
        if apps not in seen_combos:
            sampled.append(candidate)
            seen_combos.add(apps)
            if len(sampled) >= target:
                return sampled

    # Second pass: fill remaining slots
    for candidate in remaining:
        if candidate not in sampled:
            sampled.append(candidate)
            if len(sampled) >= target:
                return sampled

    return sampled


def _log_candidate_distribution(candidates: list[tuple[dict[str, Any], ...]]) -> None:
    """Log statistics about candidate distribution."""
    combo_count: Counter[tuple[str, ...]] = Counter()
    length_count: Counter[int] = Counter()

    for combo in candidates:
        apps = tuple(sorted(t["related_apps"][0] for t in combo))
        combo_count[apps] += 1
        length_count[len(combo)] += 1

    logger.info("=== Candidate Distribution ===")
    logger.info(f"Total candidates: {len(candidates)}")
    logger.info(f"Combo lengths: {dict(length_count)}")
    logger.info("Top app combinations:")
    for apps, count in combo_count.most_common(10):
        logger.info(f"  {' + '.join(apps)}: {count}")


def filter_by_quality(
    candidates: list[tuple[dict[str, Any], ...]],
    min_feasibility: float = 0.7,
) -> list[tuple[dict[str, Any], ...]]:
    """Filter candidates by quality metrics (to be called after LLM fusion).

    This is a placeholder for post-fusion filtering based on:
    - LLM feasibility_score
    - Config step validation
    - Instruction naturalness
    """
    # TODO: Implement after fusion step
    return candidates
