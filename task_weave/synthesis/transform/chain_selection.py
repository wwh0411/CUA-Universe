"""LLM-based tool-chain selection for file-based tasks."""

from __future__ import annotations

import json
import re
from typing import Any, Set

from rich.console import Console

from task_weave.synthesis.pipeline import SynthStep
from task_weave.synthesis.seed_manifest import SeedRecord


PROMPT = """\
You are selecting task-worthy tool chains for a file-based desktop GUI benchmark.

You are given:
- one concrete seed file
- semantic summary and metadata about that seed
- a list of candidate tool chains discovered from exploration
- the tool families present across all candidates

Your job:
Select the BEST tool chains for this seed. A good chain should form a natural user task on this seed.

Selection principles:
1. Treat the seed as fixed. Do not assume new assets or new scene structure will appear.
2. Prefer chains that can lead to a coherent user goal with a persistent result.
3. Navigation-only chains are weak. Workspace switching, local view, selection, and framing are supporting steps, not end goals.
4. Strong end goals usually involve at least one substantive edit such as rename, duplicate+move, transform, material change, visibility change, or export.
5. Do not reject a chain just because it is long; reject it if it feels incoherent or if the steps do not fit the seed.
6. Prefer chains that seem realistic for a competent GUI agent to complete from the initial screen in roughly 6-12 actions.
7. Do not overfit to application-specific wording. Judge whether the chain supports a natural task with a clear final result.
8. It is acceptable for a chain to combine any discovered tools, even if they came from different explore seeds, as long as it fits this seed.

**Diversity requirement (CRITICAL):**
9. Your selections MUST maximize tool-family coverage. Try to cover as many different families as possible.
10. Do NOT select more than 2 chains from the same dominant family. If you have 5 slots, they should touch at least 4 different families.
11. Chains involving under-represented families (listed below) should get a score BONUS of +2 when they are coherent.
FAMILY_HINT

Seed information:
SEED_INFO

Semantic summary:
SEED_SUMMARY

Application:
APP_DESCRIPTION

Candidate tool chains (with family tags):
CANDIDATE_CHAINS

Return ONLY JSON in this shape:
{
  "selected": [
    {
      "chain_index": 1,
      "score": 9,
      "reason": "one concise sentence"
    }
  ]
}
"""


def _parse_json_block(raw: str) -> dict[str, Any]:
    blocks = re.findall(r"```(?:json)?\s*(.*?)\s*```", raw, re.DOTALL)
    text = blocks[0] if blocks else raw.strip()
    return json.loads(text)


def _infer_tool_family(tool_name: str) -> str:
    """Extract family from tool name by taking the first segment before '_'.

    Generic: works for any app (e.g., material_create → material,
    insert_shape → insert, object_add → object). App-prefixed CLI/GUI tools
    use the first two segments so Kdenlive timeline/filter/GUI families do not
    collapse into one generic "kdenlive" bucket.
    """
    parts = tool_name.split("_")
    if len(parts) >= 3 and parts[0] in ("drawio", "gimp", "inkscape", "kdenlive", "libreoffice", "zotero"):
        return f"{parts[0]}_{parts[1]}"
    if len(parts) >= 2:
        return parts[0]
    return tool_name


def _get_chain_families(chain_tools: list[dict[str, Any]]) -> set[str]:
    """Get the set of families for a chain's tools."""
    families: set[str] = set()
    for tool in chain_tools:
        name = str(tool.get("name", "") or "")
        if name:
            families.add(_infer_tool_family(name))
    return families


def _build_family_hint(chains: list[Any]) -> str:
    """Build a family distribution hint for the prompt.

    Lists all families and flags under-represented ones.
    """
    from collections import Counter
    family_count: Counter[str] = Counter()
    for chain in chains:
        tools = _normalize_chain_items(chain)
        for fam in _get_chain_families(tools):
            family_count[fam] += 1
    if not family_count:
        return ""
    total = sum(family_count.values())
    avg = total / len(family_count) if family_count else 0
    under = [f for f, c in family_count.items() if c <= max(1, avg * 0.5)]
    lines = ["Tool families across all candidates:"]
    for fam, cnt in family_count.most_common():
        marker = " ← UNDER-REPRESENTED, bonus +2" if fam in under else ""
        lines.append(f"  - {fam}: appears in {cnt} chain(s){marker}")
    return "\n".join(lines)


def _normalize_chain_items(chain_item: Any) -> list[dict[str, Any]]:
    if isinstance(chain_item, dict) and isinstance(chain_item.get("tools"), list):
        tools = chain_item.get("tools", [])
        return [tool for tool in tools if isinstance(tool, dict)]
    if isinstance(chain_item, list):
        return [tool for tool in chain_item if isinstance(tool, dict)]
    return []


def _format_candidate_chains(chains: list[Any]) -> str:
    lines: list[str] = []
    for idx, chain in enumerate(chains, 1):
        tools = _normalize_chain_items(chain)
        families = sorted(_get_chain_families(tools))
        family_tag = ", ".join(families) if families else "?"
        tool_lines = []
        for tool in tools:
            name = str(tool.get("name", "") or "")
            desc = str(tool.get("description", "") or "")
            tool_lines.append(f"    - {name}: {desc}")
        lines.append(f"{idx}. [families: {family_tag}]")
        lines.extend(tool_lines)
    return "\n".join(lines) if lines else "(none)"


class ChainSelectionStep(SynthStep):
    name = "chain_selection"

    def build_messages(self, ctx: dict) -> list[dict]:
        seed: SeedRecord | None = ctx.get("seed_record")
        if seed is None:
            raise ValueError("ctx['seed_record'] is required")
        chains = ctx.get("candidate_chains", [])
        prompt = (
            PROMPT
            .replace("SEED_INFO", seed.to_prompt_block())
            .replace("SEED_SUMMARY", json.dumps(ctx.get("seed_semantic_summary") or {}, ensure_ascii=False))
            .replace("APP_DESCRIPTION", str(ctx.get("app_description", "Desktop GUI application")))
            .replace("FAMILY_HINT", _build_family_hint(chains))
            .replace("CANDIDATE_CHAINS", _format_candidate_chains(chains))
        )
        return [{"role": "user", "content": prompt}]

    def parse_response(self, raw: str, ctx: dict) -> dict:
        if not (raw or "").strip():
            return {"selected_chain_indices": [], "chain_selection_errors": ["empty_llm_response"], "raw_chain_selection": raw}
        try:
            payload = _parse_json_block(raw)
        except Exception as exc:
            return {
                "selected_chain_indices": [],
                "chain_selection_errors": [f"json_parse_error: {exc}"],
                "raw_chain_selection": raw,
            }

        selected = payload.get("selected", [])
        if not isinstance(selected, list):
            return {
                "selected_chain_indices": [],
                "chain_selection_errors": ["selected must be a list"],
                "raw_chain_selection": raw,
            }
        out: list[dict[str, Any]] = []
        errors: list[str] = []
        max_index = len(ctx.get("candidate_chains", []))
        for item in selected:
            if not isinstance(item, dict):
                continue
            try:
                chain_index = int(item.get("chain_index"))
            except Exception:
                continue
            if chain_index < 1 or chain_index > max_index:
                errors.append(f"invalid_chain_index:{chain_index}")
                continue
            out.append({
                "chain_index": chain_index,
                "score": int(item.get("score", 0) or 0),
                "reason": str(item.get("reason", "") or ""),
            })
        return {
            "selected_chain_indices": out,
            "chain_selection_errors": errors,
            "raw_chain_selection": raw,
        }

    def display(self, result: dict, console: Console) -> None:
        selected = result.get("selected_chain_indices", [])
        errors = result.get("chain_selection_errors", [])
        console.print(f"[dim]{self.name}: selected={len(selected)} errors={len(errors)}[/dim]")
