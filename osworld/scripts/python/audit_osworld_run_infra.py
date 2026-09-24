from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any


INFRA_KEYWORDS = (
    "timeout",
    "timed out",
    "api",
    "connection",
    "503",
    "500",
    "cuda",
    "out of memory",
    "oom",
    "vm",
    "docker",
    "vnc",
    "server",
    "failure.json",
    "traceback",
    "exception",
)


def load_manifest(path: Path) -> dict[str, list[str]]:
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise TypeError(f"manifest must be a domain -> task ids dict: {path}")
    return {str(domain): [str(task) for task in tasks] for domain, tasks in data.items()}


def find_task_dir(run_dir: Path, domain: str, task_id: str) -> Path | None:
    direct_matches = list(run_dir.glob(f"**/{domain}/{task_id}"))
    for match in direct_matches:
        if match.is_dir():
            return match
    matches = [path for path in run_dir.glob(f"**/{task_id}") if path.is_dir()]
    return matches[0] if matches else None


def read_text(path: Path, limit: int = 4000) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[:limit]


def read_json(path: Path) -> Any:
    try:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return read_text(path)


def read_score(path: Path) -> float | None:
    text = read_text(path, 200).strip()
    if not text:
        return None
    try:
        return float(text.split()[0])
    except ValueError:
        return None


def has_infra_signature(text: str) -> bool:
    lowered = text.lower()
    return any(keyword in lowered for keyword in INFRA_KEYWORDS)


def classify_task(run_dir: Path, domain: str, task_id: str, require_token_usage: bool) -> dict[str, Any]:
    task_dir = find_task_dir(run_dir, domain, task_id)
    row: dict[str, Any] = {
        "domain": domain,
        "task_id": task_id,
        "task_dir": str(task_dir) if task_dir else None,
        "status": "missing_task_dir",
        "score": None,
        "infra": True,
        "reasons": [],
    }
    if task_dir is None:
        row["reasons"].append("missing_task_dir")
        return row

    result_path = task_dir / "result.txt"
    failure_path = task_dir / "failure.json"
    token_path = task_dir / "token_usage.json"
    traj_path = task_dir / "traj.jsonl"
    runtime_path = task_dir / "runtime.log"

    if failure_path.exists():
        failure = read_json(failure_path)
        failure_text = json.dumps(failure, ensure_ascii=False) if not isinstance(failure, str) else failure
        row.update(
            {
                "status": "failure_json",
                "failure": failure,
                "infra": has_infra_signature(failure_text),
            }
        )
        row["reasons"].append("failure_json")
        if row["infra"]:
            row["reasons"].append("infra_signature")
        return row

    if not result_path.exists():
        row["status"] = "missing_result"
        row["reasons"].append("missing_result")
        if traj_path.exists():
            row["reasons"].append("has_traj")
        if runtime_path.exists() and has_infra_signature(read_text(runtime_path)):
            row["reasons"].append("runtime_infra_signature")
        return row

    score = read_score(result_path)
    row["score"] = score
    if score is None:
        row["status"] = "bad_result"
        row["infra"] = True
        row["reasons"].append("bad_result")
        return row

    if require_token_usage and not token_path.exists():
        row["status"] = "missing_token_usage"
        row["infra"] = True
        row["reasons"].append("missing_token_usage")
        return row

    row["infra"] = False
    row["status"] = "success" if score > 0 else "model_zero"
    return row


def write_outputs(rows: list[dict[str, Any]], out_dir: Path, prefix: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "total": len(rows),
        "scored": sum(1 for row in rows if row["status"] in {"success", "model_zero"}),
        "success": sum(1 for row in rows if row["status"] == "success"),
        "model_zero": sum(1 for row in rows if row["status"] == "model_zero"),
        "infra_or_unusable": sum(1 for row in rows if row["infra"]),
        "by_status": {},
        "by_domain": {},
    }
    for row in rows:
        summary["by_status"][row["status"]] = summary["by_status"].get(row["status"], 0) + 1
        domain = row["domain"]
        summary["by_domain"].setdefault(domain, {"total": 0, "success": 0, "model_zero": 0, "infra": 0})
        summary["by_domain"][domain]["total"] += 1
        if row["status"] == "success":
            summary["by_domain"][domain]["success"] += 1
        elif row["status"] == "model_zero":
            summary["by_domain"][domain]["model_zero"] += 1
        if row["infra"]:
            summary["by_domain"][domain]["infra"] += 1

    rerun: dict[str, list[str]] = {}
    for row in rows:
        if row["infra"]:
            rerun.setdefault(row["domain"], []).append(row["task_id"])

    (out_dir / f"{prefix}_audit.json").write_text(
        json.dumps({"summary": summary, "rows": rows}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (out_dir / f"{prefix}_infra_rerun_manifest.json").write_text(
        json.dumps(rerun, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# OSWorld run infra audit",
        "",
        f"- total: {summary['total']}",
        f"- scored: {summary['scored']}",
        f"- success: {summary['success']}",
        f"- model_zero: {summary['model_zero']}",
        f"- infra_or_unusable: {summary['infra_or_unusable']}",
        "",
        "## Status counts",
        "",
        "| status | count |",
        "|---|---:|",
    ]
    for status, count in sorted(summary["by_status"].items()):
        lines.append(f"| {status} | {count} |")
    lines.extend(["", "## Domain counts", "", "| domain | total | success | model_zero | infra |", "|---|---:|---:|---:|---:|"])
    for domain, counts in sorted(summary["by_domain"].items()):
        lines.append(
            f"| {domain} | {counts['total']} | {counts['success']} | {counts['model_zero']} | {counts['infra']} |"
        )
    lines.extend(["", "## Infra rerun ids", ""])
    for domain, task_ids in sorted(rerun.items()):
        lines.append(f"- {domain}: {', '.join(task_ids)}")
    (out_dir / f"{prefix}_audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--prefix", default="run")
    parser.add_argument("--require-token-usage", action="store_true")
    args = parser.parse_args()

    manifest = load_manifest(args.manifest)
    rows = [
        classify_task(args.run_dir, domain, task_id, args.require_token_usage)
        for domain, task_ids in manifest.items()
        for task_id in task_ids
    ]
    write_outputs(rows, args.out_dir, args.prefix)


if __name__ == "__main__":
    main()
