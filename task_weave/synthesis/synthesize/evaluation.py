"""Stage-by-stage evaluation helpers for the file-based Blender pipeline."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _safe_load_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return _load_json(path)
    except Exception:
        return None


def _safe_load_any(run_dir: Path, *names: str) -> Any:
    for name in names:
        data = _safe_load_json(run_dir / name)
        if data is not None:
            return data
    return None


def _is_import_or_open_tool(name: str, description: str) -> bool:
    text = f"{name} {description}".lower()
    patterns = [
        r"\bimport\b",
        r"\bopen\b",
        r"\bfile browser\b",
        r"\bglb\b",
        r"\bgltf\b",
    ]
    return any(re.search(pattern, text) for pattern in patterns)


def _instruction_requires_manual_open(instruction: str) -> bool:
    text = instruction.lower()
    patterns = [
        r"\bopen\b.*\bfile\b",
        r"\bimport\b.*\bfile\b",
        r"\bfile > import\b",
        r"\bmanually open\b",
    ]
    return any(re.search(pattern, text) for pattern in patterns)


def evaluate_explore_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir)
    stage0 = _safe_load_any(run_dir, "step0_seed_capture.json", "stage0_seed_capture.json") or {}
    stage0b = _safe_load_any(run_dir, "step0b_seed_semantic_summary.json", "stage0b_seed_semantic_summary.json") or {}
    stage1 = _safe_load_any(run_dir, "step1_tool_fabrication.json", "stage1_tool_fabrication.json") or {}
    stage2 = _safe_load_any(run_dir, "step2_tool_filter.json", "stage2_tool_filter.json") or {}

    tool_candidates = stage1.get("tool_candidates", []) or []
    filtered_tools = stage2.get("filtered_tools", []) or []
    semantic_summary = stage0b.get("seed_semantic_summary", {}) or {}
    semantic_errors = stage0b.get("seed_semantic_summary_errors", []) or []

    candidate_import_tools = [
        tool for tool in tool_candidates
        if _is_import_or_open_tool(tool.get("name", ""), tool.get("description", ""))
    ]
    filtered_import_tools = [
        tool for tool in filtered_tools
        if _is_import_or_open_tool(tool.get("name", ""), tool.get("description", ""))
    ]

    return {
        "run_dir": str(run_dir),
        "seed_id": stage0.get("seed_id", ""),
        "goal_name": stage0.get("goal_name", ""),
        "stage0_capture": {
            "ok": bool(stage0.get("screenshot_count", 0) > 0),
            "screenshot_count": int(stage0.get("screenshot_count", 0) or 0),
            "action_history_count": int(stage0.get("action_history_count", 0) or 0),
        },
        "stage0b_semantic_summary": {
            "ok": bool(semantic_summary) and not semantic_errors,
            "likely_asset_type": semantic_summary.get("likely_asset_type", ""),
            "confidence": semantic_summary.get("confidence", None),
            "known_asset": semantic_summary.get("likely_asset_type", "") not in ("", "unknown"),
            "errors": semantic_errors,
        },
        "stage1_tool_fabrication": {
            "ok": len(tool_candidates) > 0,
            "tool_candidates": len(tool_candidates),
            "import_or_open_candidates": len(candidate_import_tools),
            "sample_tools": [tool.get("name", "") for tool in tool_candidates[:5]],
        },
        "stage2_tool_filter": {
            "ok": len(filtered_tools) > 0,
            "filtered_tools": len(filtered_tools),
            "import_or_open_filtered": len(filtered_import_tools),
            "sample_tools": [tool.get("name", "") for tool in filtered_tools[:5]],
        },
    }


def evaluate_single_pipeline_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir)
    explore_eval = evaluate_explore_run(run_dir)
    stage3 = _safe_load_any(run_dir, "step3_tool_deduplication.json", "stage3_tool_deduplication.json") or {}
    stage4 = _safe_load_any(run_dir, "step4_tool_chain.json", "stage4_tool_chain.json") or {}
    stage5 = _safe_load_any(run_dir, "step5_task_package.json", "stage5_task_package.json") or {}

    tool_pool = stage3.get("tool_pool", []) or []
    tool_chain = stage4.get("tool_chain", []) or []
    task_package = stage5.get("task_package", {}) or {}
    task_errors = stage5.get("task_package_errors", []) or []
    instruction = str(task_package.get("instruction", "") or "")

    return {
        "run_dir": str(run_dir),
        "exploration": explore_eval,
        "stage3_tool_deduplication": {
            "ok": len(tool_pool) > 0,
            "tool_pool": len(tool_pool),
            "sample_tools": [tool.get("name", "") for tool in tool_pool[:5]],
        },
        "stage4_tool_chain": {
            "ok": len(tool_chain) > 0,
            "tool_chain": len(tool_chain),
            "sample_tools": [tool.get("name", "") for tool in tool_chain[:5]],
        },
        "stage5_task_package": {
            "ok": bool(task_package) and not task_errors,
            "instruction": instruction,
            "task_package_errors": task_errors,
            "manual_open_violation": _instruction_requires_manual_open(instruction),
            "setup_files": len(task_package.get("light_setup_spec", {}).get("files_to_place", []) or []),
            "related_apps": task_package.get("related_apps", []),
        },
    }


def evaluate_split_pipeline_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir)
    explore_runs_summary = _safe_load_any(run_dir, "step3_explore_runs_summary.json", "explore_runs_summary.json") or []
    candidate_chains = _safe_load_any(run_dir, "step4_candidate_tool_chains.json", "candidate_tool_chains.json") or []
    global_tool_pool = _safe_load_any(run_dir, "step3_explore_global_tool_pool.json", "explore_global_tool_pool.json") or []
    global_filter = _safe_load_any(run_dir, "step3_explore_global_tool_filter.json", "explore_global_tool_filter.json") or {}
    setup_seed_task_packages = _safe_load_any(run_dir, "step5_setup_seed_task_packages.json", "setup_seed_task_packages.json") or []
    summary = _safe_load_any(run_dir, "step6_summary.json", "summary.json") or {}

    if not explore_runs_summary:
        discovered = []
        explore_root = run_dir / "explore_runs"
        if explore_root.exists():
            stage0_paths = sorted(explore_root.glob("*/*/step0_seed_capture.json"))
            if not stage0_paths:
                stage0_paths = sorted(explore_root.glob("*/*/stage0_seed_capture.json"))
            for stage0_path in stage0_paths:
                stage0 = _safe_load_json(stage0_path) or {}
                discovered.append({
                    "seed_id": stage0.get("seed_id", ""),
                    "goal_name": stage0.get("goal_name", ""),
                    "tool_candidates": 0,
                    "filtered_tools": 0,
                    "run_dir": str(stage0_path.parent),
                    "stage_error": "",
                })
        explore_runs_summary = discovered

    explore_evals = []
    for item in explore_runs_summary:
        nested = item.get("run_dir", "")
        if nested and Path(nested).exists():
            run_eval = evaluate_explore_run(nested)
        else:
            run_eval = {
                "run_dir": nested,
                "seed_id": item.get("seed_id", ""),
                "goal_name": item.get("goal_name", ""),
                "stage0_capture": {"ok": False, "screenshot_count": 0, "action_history_count": 0},
                "stage0b_semantic_summary": {"ok": False, "likely_asset_type": "", "confidence": None, "known_asset": False, "errors": []},
                "stage1_tool_fabrication": {"ok": False, "tool_candidates": 0, "import_or_open_candidates": 0, "sample_tools": []},
                "stage2_tool_filter": {"ok": False, "filtered_tools": 0, "import_or_open_filtered": 0, "sample_tools": []},
            }
        run_eval["stage_error"] = item.get("stage_error", "")
        explore_evals.append(run_eval)

    task_results = []
    valid_task_count = 0
    manual_open_violations = 0
    for item in setup_seed_task_packages:
        pkg = item.get("task_package", {}) or {}
        instruction = str(pkg.get("instruction", "") or "")
        errors = item.get("task_package_errors", []) or []
        if pkg and not errors:
            valid_task_count += 1
        if _instruction_requires_manual_open(instruction):
            manual_open_violations += 1
        task_results.append({
            "seed_id": item.get("seed_id", ""),
            "chain_index": item.get("chain_index", 0),
            "ok": bool(pkg) and not errors,
            "instruction": instruction,
            "task_package_errors": errors,
            "task_dir": item.get("task_dir", ""),
        })

    global_filtered_tools = global_filter.get("filtered_tools", []) or []
    global_import_tools = [
        tool for tool in global_filtered_tools
        if _is_import_or_open_tool(tool.get("name", ""), tool.get("description", ""))
    ]

    return {
        "run_dir": str(run_dir),
        "summary": summary,
        "exploration_runs": explore_evals,
        "global_tool_pool": {
            "ok": len(global_tool_pool) > 0,
            "tool_pool": len(global_tool_pool),
            "filtered_tools": len(global_filtered_tools),
            "import_or_open_filtered": len(global_import_tools),
            "sample_tools": [tool.get("name", "") for tool in global_tool_pool[:8]],
        },
        "candidate_tool_chains": {
            "ok": len(candidate_chains) > 0,
            "count": len(candidate_chains),
            "samples": [
                [tool.get("name", "") for tool in chain]
                for chain in candidate_chains[:5]
            ],
        },
        "setup_seed_synthesis": {
            "ok": valid_task_count > 0,
            "total": len(setup_seed_task_packages),
            "valid": valid_task_count,
            "manual_open_violations": manual_open_violations,
            "samples": task_results[:8],
        },
    }


def evaluate_run_dir(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir)
    if (
        (run_dir / "step5_setup_seed_task_packages.json").exists()
        or (run_dir / "setup_seed_task_packages.json").exists()
        or (run_dir / "step3_explore_runs_summary.json").exists()
        or (run_dir / "explore_runs_summary.json").exists()
        or (run_dir / "explore_runs").exists()
    ):
        return evaluate_split_pipeline_run(run_dir)
    if (run_dir / "step5_task_package.json").exists() or (run_dir / "stage5_task_package.json").exists():
        return evaluate_single_pipeline_run(run_dir)
    return evaluate_explore_run(run_dir)


def render_markdown_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# File-Based Stage Evaluation")
    lines.append("")
    lines.append(f"- run_dir: `{report.get('run_dir', '')}`")

    if "exploration_runs" in report:
        summary = report.get("summary", {})
        lines.append(f"- explore_runs: `{summary.get('explore_runs', 0)}`")
        lines.append(f"- explore_failures: `{summary.get('explore_failures', 0)}`")
        lines.append(f"- tool_pool: `{summary.get('tool_pool', 0)}`")
        lines.append(f"- candidate_tool_chains: `{summary.get('candidate_tool_chains', 0)}`")
        lines.append(f"- synthesized_tasks: `{summary.get('synthesized_tasks', 0)}`")
        lines.append("")
        lines.append("## Exploration Runs")
        lines.append("")
        for item in report.get("exploration_runs", []):
            s0 = item.get("stage0_capture", {})
            s0b = item.get("stage0b_semantic_summary", {})
            s1 = item.get("stage1_tool_fabrication", {})
            s2 = item.get("stage2_tool_filter", {})
            lines.append(
                f"- `{item.get('seed_id', '')} / {item.get('goal_name', '')}`: "
                f"capture={s0.get('screenshot_count', 0)}, "
                f"semantic=`{s0b.get('likely_asset_type', '')}`, "
                f"tools={s1.get('tool_candidates', 0)}, "
                f"filtered={s2.get('filtered_tools', 0)}, "
                f"import_filtered={s2.get('import_or_open_filtered', 0)}"
            )
            if item.get("stage_error"):
                lines.append(f"  failure: `{item['stage_error']}`")
        lines.append("")
        g = report.get("global_tool_pool", {})
        lines.append("## Global Tool Pool")
        lines.append("")
        lines.append(f"- tool_pool: `{g.get('tool_pool', 0)}`")
        lines.append(f"- filtered_tools: `{g.get('filtered_tools', 0)}`")
        lines.append(f"- import_or_open_filtered: `{g.get('import_or_open_filtered', 0)}`")
        lines.append(f"- samples: `{g.get('sample_tools', [])}`")
        lines.append("")
        c = report.get("candidate_tool_chains", {})
        lines.append("## Candidate Tool Chains")
        lines.append("")
        lines.append(f"- count: `{c.get('count', 0)}`")
        lines.append(f"- samples: `{c.get('samples', [])}`")
        lines.append("")
        s = report.get("setup_seed_synthesis", {})
        lines.append("## Setup Seed Synthesis")
        lines.append("")
        lines.append(f"- total: `{s.get('total', 0)}`")
        lines.append(f"- valid: `{s.get('valid', 0)}`")
        lines.append(f"- manual_open_violations: `{s.get('manual_open_violations', 0)}`")
        for item in s.get("samples", []):
            lines.append(
                f"- `{item.get('seed_id', '')} / chain_{item.get('chain_index', 0):02d}`: "
                f"ok={item.get('ok', False)} instruction=`{item.get('instruction', '')}`"
            )
    else:
        lines.append("")
        lines.append("## Stages")
        lines.append("")
        if "exploration" in report:
            exp = report["exploration"]
        else:
            exp = report
        lines.append(f"- stage0_capture: `{exp.get('stage0_capture', {})}`")
        lines.append(f"- stage0b_semantic_summary: `{exp.get('stage0b_semantic_summary', {})}`")
        lines.append(f"- stage1_tool_fabrication: `{exp.get('stage1_tool_fabrication', {})}`")
        lines.append(f"- stage2_tool_filter: `{exp.get('stage2_tool_filter', {})}`")
        if "stage3_tool_deduplication" in report:
            lines.append(f"- stage3_tool_deduplication: `{report.get('stage3_tool_deduplication', {})}`")
            lines.append(f"- stage4_tool_chain: `{report.get('stage4_tool_chain', {})}`")
            lines.append(f"- stage5_task_package: `{report.get('stage5_task_package', {})}`")
    lines.append("")
    return "\n".join(lines)
