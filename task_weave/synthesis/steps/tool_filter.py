"""ToolFilterStep — score fabricated desktop tool candidates and filter by threshold."""

import json
import re

from loguru import logger
from rich.console import Console
from rich.table import Table

from task_weave.synthesis.pipeline import SynthStep


PROMPT = """
You are evaluating candidate tool designs for desktop GUI automation.

Each tool is a high-level abstraction over a sequence of desktop GUI actions (mouse clicks, keyboard shortcuts, menu navigation, drag-and-drop, text input, etc.). Your job is to score each tool on a scale from 1 to 10 based on the following criteria:

Scoring criteria:
1. **Domain specificity** (1–3 pts): Is the tool specific to this application's workflows and data, rather than a generic mouse/keyboard utility?
2. **Multi-step complexity** (1–3 pts): Does it require multiple non-trivial GUI interactions that justify abstraction as a single callable tool?
3. **Practical usefulness** (1–2 pts): Does it enable realistic, meaningful user goals that an agent might need to accomplish?
4. **Description clarity** (1–2 pts): Does the description clearly specify the GUI steps involved?

Scoring scale:
- 9–10: Excellent — highly specific, complex, useful, and clearly described
- 7–8: Good — passes all criteria with minor weaknesses
- 5–6: Acceptable — meets some criteria but lacks specificity or complexity
- 3–4: Weak — too generic, trivial, or vague
- 1–2: Poor — not suitable (e.g., a single-step action, completely generic)

Tools to evaluate:

TOOL_LIST

Output format — return ONLY a valid JSON array, no extra text:
[
  {
    "name": "<tool_name>",
    "score": <integer 1–10>,
    "reason": "<one sentence justification>"
  },
  ...
]
"""

DEFAULT_THRESHOLD = 6.0


class ToolFilterStep(SynthStep):
    """Score all tool candidates in one LLM call and filter by threshold."""

    name = "tool_filter"

    def build_messages(self, ctx: dict) -> list[dict]:
        candidates = ctx.get("tool_candidates", [])
        if not candidates:
            raise ValueError("[tool_filter] No tool_candidates found in ctx.")

        tool_list_str = "\n\n".join(
            f"Tool {i + 1}:\n"
            f"  name: {t.get('name', '(unnamed)')}\n"
            f"  description: {t.get('description', '(no description)')}\n"
            f"  rationale: {t.get('rationale', '(no rationale)')}"
            for i, t in enumerate(candidates)
        )
        prompt = PROMPT.replace("TOOL_LIST", tool_list_str)
        return [{"role": "user", "content": prompt}]

    def parse_response(self, raw: str, ctx: dict) -> dict:
        threshold = ctx.get("score_threshold", DEFAULT_THRESHOLD)
        candidates = ctx.get("tool_candidates", [])
        candidate_by_name = {t.get("name", ""): t for t in candidates}

        scores: list[dict] = []
        json_match = re.search(r"\[.*\]", raw, re.DOTALL)
        if json_match:
            try:
                scores = json.loads(json_match.group(0))
            except json.JSONDecodeError as e:
                logger.warning(f"[{self.name}] JSON parse failed: {e}. Raw:\n{raw[:500]}")

        if not scores:
            logger.warning(f"[{self.name}] Could not parse scores; returning all candidates unfiltered.")
            scored_tools = [dict(t, score=0, score_reason="parse error") for t in candidates]
            return {"scored_tools": scored_tools, "filtered_tools": candidates}

        scored_tools: list[dict] = []
        for s in scores:
            name = s.get("name", "")
            base = dict(candidate_by_name.get(name, {"name": name}))
            base["score"] = s.get("score", 0)
            base["score_reason"] = s.get("reason", "")
            scored_tools.append(base)

        scored_names = {t["name"] for t in scored_tools}
        for t in candidates:
            if t.get("name") not in scored_names:
                logger.warning(f"[{self.name}] Model did not score tool '{t.get('name')}'; assigning score 0.")
                scored_tools.append(dict(t, score=0, score_reason="not scored by model"))

        filtered_tools = [t for t in scored_tools if t.get("score", 0) >= threshold]
        logger.info(f"[{self.name}] {len(filtered_tools)}/{len(scored_tools)} tool(s) passed threshold {threshold}")
        return {"scored_tools": scored_tools, "filtered_tools": filtered_tools}

    def display(self, result: dict, console: Console) -> None:
        scored = result.get("scored_tools", [])
        filtered = result.get("filtered_tools", [])
        threshold = DEFAULT_THRESHOLD

        table = Table(title="Tool Scores", show_lines=True)
        table.add_column("Score", style="bold", width=6, justify="center")
        table.add_column("Name", style="cyan", min_width=28)
        table.add_column("Reason", style="white")

        for t in sorted(scored, key=lambda x: x.get("score", 0), reverse=True):
            score = t.get("score", 0)
            style = "green" if score >= threshold else "dim red"
            mark = "✓" if score >= threshold else "✗"
            table.add_row(
                f"[{style}]{mark} {score}[/{style}]",
                t.get("name", ""),
                t.get("score_reason", ""),
            )

        console.print(table)
        console.print(
            f"[bold green]{len(filtered)}[/bold green] / {len(scored)} tool(s) "
            f"passed threshold [bold]{threshold}[/bold]"
        )
