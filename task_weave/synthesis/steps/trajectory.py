"""TrajectoryStep — hybrid trajectory generation: LLM proposal + random sampling + task seeds."""

from __future__ import annotations

import json
import random
import re

from loguru import logger
from rich.console import Console
from rich.table import Table

from task_weave.synthesis.pipeline import SynthStep, call_llm


DEFAULT_NUM_TRAJECTORIES = 20
DEFAULT_MIN_TOOLS = 3
DEFAULT_MAX_TOOLS = 6
DEFAULT_THRESHOLD = 6.0
DEFAULT_LLM_RATIO = 0.6

# ---------------------------------------------------------------------------
# Prompt: cluster tools by functional domain
# ---------------------------------------------------------------------------

CLUSTER_PROMPT = """
You are analyzing a set of GUI automation tools for a desktop application.

Group these tools into NUM_CATEGORIES functional categories based on what part of the application they operate on or what kind of user goal they serve.
Note: tools may be of type "gui" (mouse/keyboard) or "cli" (command-line). You may use this as one signal for grouping, but prioritize functional domain over tool type.
Each category should contain 3–6 tools. If a tool could fit multiple categories, place it in the most specific one.

Available tools:
TOOL_LIST

Output format — return ONLY a valid JSON array, no extra text:
[
  {
    "category": "<short category name, e.g. File Management>",
    "tools": ["<tool_name_1>", "<tool_name_2>", ...]
  },
  ...
]
"""

# ---------------------------------------------------------------------------
# Prompt: LLM proposes coherent multi-tool sequences
# ---------------------------------------------------------------------------

PROPOSE_PROMPT = """
You are designing multi-step tool sequences for desktop GUI automation benchmark tasks.

You have a pool of tools grouped by functional category. Your job is to propose PROPOSAL_COUNT ordered tool sequences that together accomplish meaningful, realistic user goals.

Guidelines:
Tool types in the pool:
- **"gui"** tools require mouse/keyboard interactions; best for visual/spatial operations and tasks requiring screen feedback.
- **"cli"** tools execute instantly via command line; best for data-heavy, precise, repetitive, or batch operations.

Design sequences that use the **fastest path** to accomplish the goal:
- Prefer CLI tools for setup, batch operations, exact value setting, and file manipulation.
- Prefer GUI tools for layout, visual inspection, and spatially-dependent operations.

**CRITICAL: At least HALF of your proposed sequences MUST mix both gui and cli tools.**
Mixed-mode patterns to follow:
- CLI query → GUI visual action → CLI export (e.g. find items by CLI, tag them in GUI, export via CLI)
- GUI navigation → CLI batch operation (e.g. select collection in GUI, export all items via CLI)
- CLI setup → GUI interaction → CLI verification (e.g. create collection via CLI, drag items in GUI, verify via CLI)
- GUI discovery → CLI action (e.g. search in GUI, then use CLI to process results)
Do NOT produce mostly pure-CLI or pure-GUI sequences. The benchmark specifically tests agents that can switch between interaction modes.

- Prefer sequences that combine tools from DIFFERENT categories (cross-workflow tasks are more interesting).
- Each sequence should have a natural causal order: earlier tools enable or set up later ones.
- Sequences MUST be between MIN_TOOLS and MAX_TOOLS tools long. Do not output a sequence with fewer than MIN_TOOLS tools even if the shorter workflow seems sufficient.
- When MIN_TOOLS is 5 or higher, design an end-to-end task arc with setup/discovery, editing, configuration, execution, comparison/review, and verification phases. Avoid padding with irrelevant tools; every tool must change, inspect, or validate a persistent outcome.
- Avoid trivial repetitions (e.g. three tools that all do the same thing).
- Each sequence should feel like a coherent user story.

Tool groups:
TOOL_GROUPS

Full tool pool (for reference):
TOOL_POOL

Output format — return ONLY a valid JSON array, no extra text:
[
  {
    "id": <integer starting from 1>,
    "tools": [
      {"name": "<tool_name>", "description": "<tool description>"},
      ...
    ],
    "task_hint": "<one sentence describing the user goal this sequence accomplishes>"
  },
  ...
]
"""

# ---------------------------------------------------------------------------
# Prompt: score all candidate sequences
# ---------------------------------------------------------------------------

SCORE_PROMPT = """
You are evaluating candidate tool-call sequences (trajectories) for desktop application automation.

A trajectory is an ordered sequence of tool calls that together accomplish a meaningful user task. Each tool is a high-level abstraction implemented by orchestrating desktop CLI or GUI actions 

Your job is to score each trajectory based on how realistic, coherent, and useful it would be as part of a benchmark task.

Requested trajectory length: MIN_TOOLS to MAX_TOOLS tools.

Scoring criteria:
1. **Coherence** (1–3 pts): Do the tools form a logical, ordered flow? Does each step naturally lead to the next?
2. **Realism** (1–3 pts): Could a real user plausibly need to perform this exact combination of actions in this order?
3. **Synergy** (1–2 pts): Do the tools complement each other rather than being a random grab-bag?
4. **Non-triviality** (1–2 pts): Is the combined task meaningfully complex — more interesting than calling each tool in isolation?
5. **Mode mixing** (1–3 pts): Does the sequence naturally combine CLI and GUI tools? Sequences that mix both modes (e.g. CLI query → GUI action → CLI export) get full points. Pure-CLI or pure-GUI sequences get at most 1 point here.
6. **Length discipline**: If a trajectory contains fewer than MIN_TOOLS tools, score it at most 4 no matter how coherent it is. If it reaches MIN_TOOLS tools by adding unrelated filler, score it at most 5.

Scoring scale:
- 9–10: Excellent — highly coherent, realistic, synergistic, non-trivial, and mixes CLI+GUI naturally
- 7–8: Good — passes most criteria with minor weaknesses
- 5–6: Acceptable — makes some sense but lacks strong coherence or mode mixing
- 3–4: Weak — arbitrary combination, low coherence
- 1–2: Poor — tools are unrelated or the sequence makes no sense

Available tools:
TOOL_POOL

Trajectories to evaluate:
TRAJECTORY_LIST

Output format — return ONLY a valid JSON array, no extra text:
[
  {
    "id": <trajectory_id>,
    "score": <integer 1–10>,
    "reason": "<one sentence justification>",
    "task_hint": "<one sentence describing the user goal this trajectory would accomplish>"
  },
  ...
]
"""


# ---------------------------------------------------------------------------
# Helper: format a single tool entry for LLM prompts
# ---------------------------------------------------------------------------

def _format_tool(t: dict) -> str:
    """Return a prompt-friendly one-line description of a tool.

    Any tool with a ``usage`` field is treated as CLI so app registries do not
    need to redundantly set ``type="cli"``. GUI tools are labeled explicitly
    to give the LLM a stable mode signal during clustering/proposal/scoring.
    """
    name = t.get("name", "?")
    desc = t.get("description", "")
    if t.get("usage"):
        return f"- {name} [CLI]: {desc}  |  usage: {t['usage']}"
    procedure = t.get("procedure")
    if procedure:
        return f"- {name} [GUI]: {desc}\n  Procedure:\n  " + "\n  ".join(procedure.splitlines())
    return f"- {name} [GUI]: {desc}"


def _project_tool_for_chain(t: dict, *, description_override: str | None = None) -> dict:
    """Keep enough metadata so downstream chain logs preserve CLI/GUI identity."""
    desc = description_override if description_override is not None else t.get("description", "")
    usage = t.get("usage", "")
    mode = str(t.get("mode", "") or "")
    if not mode:
        mode = "cli" if usage else "gui"

    projected = {
        "name": t.get("name", "?"),
        "description": desc,
        "mode": mode,
    }
    if usage:
        projected["usage"] = usage
    tool_type = str(t.get("type", "") or "")
    if tool_type:
        projected["type"] = tool_type
    return projected


# ---------------------------------------------------------------------------
# Pure-Python sampling helper (unchanged)
# ---------------------------------------------------------------------------

def sample_trajectories(
    tool_pool: list[dict],
    num_trajectories: int = DEFAULT_NUM_TRAJECTORIES,
    min_tools: int = DEFAULT_MIN_TOOLS,
    max_tools: int = DEFAULT_MAX_TOOLS,
    seed: int | None = None,
) -> list[dict]:
    if not tool_pool:
        return []

    max_tools = min(max_tools, len(tool_pool))
    min_tools = min(min_tools, max_tools)

    rng = random.Random(seed)
    seen: set[tuple[str, ...]] = set()
    trajectories: list[dict] = []
    max_attempts = num_trajectories * 20

    for _ in range(max_attempts):
        if len(trajectories) >= num_trajectories:
            break
        k = rng.randint(min_tools, max_tools)
        selected = rng.sample(tool_pool, k)
        key = tuple(sorted(t["name"] for t in selected))
        if key in seen:
            continue
        seen.add(key)
        trajectories.append({
            "id": len(trajectories) + 1,
            "tools": [_project_tool_for_chain(t) for t in selected],
        })

    logger.info(f"[trajectory] sampled {len(trajectories)} unique random trajectory candidate(s)")
    return trajectories


# ---------------------------------------------------------------------------
# TrajectoryStep
# ---------------------------------------------------------------------------

class TrajectoryStep(SynthStep):
    """Hybrid trajectory generation: LLM cluster + propose + random sampling + seed merge → score → filter."""

    name = "trajectory"

    # ------------------------------------------------------------------
    # Internal LLM helpers
    # ------------------------------------------------------------------

    def _cluster_tools(
        self,
        tool_pool: list[dict],
        model_name: str,
        base_url: str,
        api_key: str,
    ) -> list[dict]:
        """Ask LLM to group tools into functional categories."""
        # Dynamic category count: ~1 category per 5-8 tools, clamped to [4, 15]
        n_tools = len(tool_pool)
        min_cats = max(4, n_tools // 8)
        max_cats = max(min_cats + 2, n_tools // 5)
        max_cats = min(max_cats, 15)
        num_categories_str = f"{min_cats}–{max_cats}"

        tool_list_str = "\n".join(_format_tool(t) for t in tool_pool)
        prompt = CLUSTER_PROMPT.replace("TOOL_LIST", tool_list_str).replace("NUM_CATEGORIES", num_categories_str)
        raw = call_llm(model_name, base_url, api_key,
                       [{"role": "user", "content": prompt}],
                       max_tokens=65536, temperature=0.3)

        clusters: list[dict] = []
        m = re.search(r"\[.*\]", raw, re.DOTALL)
        if m:
            try:
                clusters = json.loads(m.group(0))
            except json.JSONDecodeError as e:
                logger.warning(f"[trajectory] cluster JSON parse error: {e}")

        if clusters:
            logger.info(f"[trajectory] {len(clusters)} tool cluster(s) identified")
        else:
            logger.warning("[trajectory] clustering failed, will skip LLM proposal")
        return clusters

    def _propose_by_llm(
        self,
        tool_pool: list[dict],
        clusters: list[dict],
        n: int,
        min_tools: int,
        max_tools: int,
        model_name: str,
        base_url: str,
        api_key: str,
    ) -> list[dict]:
        """Ask LLM to propose n coherent cross-domain tool sequences.

        Batched: a single request for a large ``n`` (e.g. 90) makes the model
        emit a huge JSON array and reliably ReadTimeouts. We split the request
        into small batches, dedup across batches by sorted tool-name key, and
        merge. Each batch is a small, fast generation.
        """
        if not clusters or n <= 0:
            return []

        BATCH_SIZE = 15  # keep each generation small enough to avoid ReadTimeout

        tool_pool_str = "\n".join(_format_tool(t) for t in tool_pool)
        groups_lines = []
        for g in clusters:
            tools_in_group = ", ".join(g.get("tools", []))
            groups_lines.append(f"  {g.get('category', '?')}: {tools_in_group}")
        tool_groups_str = "\n".join(groups_lines)

        name_to_tool = {t["name"]: t for t in tool_pool}
        result: list[dict] = []
        seen_keys: set[tuple[str, ...]] = set()
        num_batches = (n + BATCH_SIZE - 1) // BATCH_SIZE

        for batch_idx in range(num_batches):
            remaining = n - len(result)
            if remaining <= 0:
                break
            batch_n = min(BATCH_SIZE, remaining)
            prompt = (
                PROPOSE_PROMPT
                .replace("PROPOSAL_COUNT", str(batch_n))
                .replace("MIN_TOOLS", str(min_tools))
                .replace("MAX_TOOLS", str(max_tools))
                .replace("TOOL_GROUPS", tool_groups_str)
                .replace("TOOL_POOL", tool_pool_str)
            )
            # Nudge temperature up per batch to diversify across batches.
            temp = min(0.95, 0.7 + 0.05 * batch_idx)
            try:
                raw = call_llm(model_name, base_url, api_key,
                               [{"role": "user", "content": prompt}],
                               max_tokens=16384, temperature=temp)
            except Exception as e:
                logger.warning(f"[trajectory] propose batch {batch_idx + 1}/{num_batches} failed: {e}")
                continue

            proposed: list[dict] = []
            m = re.search(r"\[.*\]", raw, re.DOTALL)
            if m:
                try:
                    proposed = json.loads(m.group(0))
                except json.JSONDecodeError as e:
                    logger.warning(f"[trajectory] propose batch {batch_idx + 1} JSON parse error: {e}")

            for item in proposed:
                tools = []
                for t in item.get("tools", []):
                    name = t.get("name", "")
                    source_tool = name_to_tool.get(name, {})
                    desc = t.get("description") or source_tool.get("description", "")
                    if name:
                        tools.append(_project_tool_for_chain(source_tool or {"name": name}, description_override=desc))
                if len(tools) >= min_tools:
                    key = tuple(sorted(t["name"] for t in tools))
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    result.append({
                        "id": len(result) + 1,
                        "tools": tools,
                        "task_hint": item.get("task_hint", ""),
                    })
            logger.info(
                f"[trajectory] propose batch {batch_idx + 1}/{num_batches} "
                f"(temp={temp:.2f}) → {len(result)}/{n} unique so far"
            )

        logger.info(f"[trajectory] LLM proposed {len(result)} trajectory candidate(s) across {num_batches} batch(es)")
        return result

    def _score_trajectories(
        self,
        candidates: list[dict],
        tool_pool: list[dict],
        model_name: str,
        base_url: str,
        api_key: str,
        min_tools: int,
        max_tools: int,
        max_tokens: int,
    ) -> list[dict]:
        """Score all candidates. Batched to avoid ReadTimeout on large pools:
        a single call over 150+ candidates produces a huge prompt and a long
        JSON reply that times out. We score in batches and concatenate."""
        SCORE_BATCH = 30
        tool_pool_str = "\n".join(_format_tool(t) for t in tool_pool)

        def _score_batch(batch: list[dict]) -> list[dict]:
            traj_lines: list[str] = []
            for traj in batch:
                steps = "\n".join(
                    f"  Step {i + 1}: {tool['name']} — {tool['description']}"
                    for i, tool in enumerate(traj["tools"])
                )
                hint = traj.get("task_hint", "")
                hint_line = f"\n  (Task hint: {hint})" if hint else ""
                traj_lines.append(f"Trajectory {traj['id']}:{hint_line}\n{steps}")
            trajectory_list_str = "\n\n".join(traj_lines)

            prompt = (
                SCORE_PROMPT
                .replace("TOOL_POOL", tool_pool_str)
                .replace("TRAJECTORY_LIST", trajectory_list_str)
                .replace("MIN_TOOLS", str(min_tools))
                .replace("MAX_TOOLS", str(max_tools))
            )
            try:
                raw = call_llm(model_name, base_url, api_key,
                               [{"role": "user", "content": prompt}],
                               max_tokens=max_tokens, temperature=0.3)
            except Exception as e:
                logger.warning(f"[trajectory] score batch failed: {e}")
                return []
            m = re.search(r"\[.*\]", raw, re.DOTALL)
            if not m:
                return []
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError as e:
                logger.warning(f"[trajectory] score JSON parse error: {e}")
                return []

        if len(candidates) <= SCORE_BATCH:
            return _score_batch(candidates)

        scores: list[dict] = []
        num_batches = (len(candidates) + SCORE_BATCH - 1) // SCORE_BATCH
        for bi in range(num_batches):
            batch = candidates[bi * SCORE_BATCH:(bi + 1) * SCORE_BATCH]
            scores.extend(_score_batch(batch))
            logger.info(f"[trajectory] score batch {bi + 1}/{num_batches} → {len(scores)} scores so far")
        return scores

    # ------------------------------------------------------------------
    # Override run() — orchestrate all steps
    # ------------------------------------------------------------------

    def build_messages(self, ctx: dict) -> list[dict]:
        # Not used — run() is overridden
        raise NotImplementedError

    def parse_response(self, raw: str, ctx: dict) -> dict:
        # Not used — run() is overridden
        raise NotImplementedError

    def run(
        self,
        ctx: dict,
        model_name: str,
        base_url: str,
        api_key: str,
        console: Console,
        temperature: float = 0.7,
        max_tokens: int = 65536,
    ) -> dict:
        tool_pool: list[dict] = ctx.get("tool_pool", [])
        if not tool_pool:
            raise ValueError("[trajectory] ctx['tool_pool'] is empty.")

        num = ctx.get("num_trajectories", DEFAULT_NUM_TRAJECTORIES)
        min_t = ctx.get("trajectory_min_tools", DEFAULT_MIN_TOOLS)
        max_t = ctx.get("trajectory_max_tools", DEFAULT_MAX_TOOLS)
        max_t = min(max_t, len(tool_pool))
        min_t = min(min_t, max_t)
        seed = ctx.get("trajectory_seed", None)
        threshold = ctx.get("trajectory_threshold", DEFAULT_THRESHOLD)
        llm_ratio = ctx.get("trajectory_llm_ratio", DEFAULT_LLM_RATIO)
        seeded: list[dict] = ctx.get("seeded_trajectories", [])

        n_llm = int(num * llm_ratio)
        n_random = num - n_llm

        # ------------------------------------------------------------------
        # 1. Cluster tools
        # ------------------------------------------------------------------
        logger.info(f"[trajectory] step 1/3 — clustering {len(tool_pool)} tools")
        clusters = self._cluster_tools(tool_pool, model_name, base_url, api_key)

        # ------------------------------------------------------------------
        # 2. LLM proposal (if clustering succeeded and n_llm > 0)
        # ------------------------------------------------------------------
        logger.info(f"[trajectory] step 2/3 — LLM proposing {n_llm} trajectories")
        llm_proposed = self._propose_by_llm(
            tool_pool, clusters, n_llm, min_t, max_t,
            model_name, base_url, api_key,
        )

        # ------------------------------------------------------------------
        # 3. Random sampling for diversity
        # ------------------------------------------------------------------
        logger.info(f"[trajectory] step 3/3 — random sampling {n_random} trajectories")
        random_sampled = sample_trajectories(tool_pool, n_random, min_t, max_t, seed)

        # ------------------------------------------------------------------
        # 4. Merge all sources + dedup by sorted tool name key
        # ------------------------------------------------------------------
        all_raw = list(llm_proposed) + list(random_sampled) + list(seeded)
        seen_keys: set[tuple[str, ...]] = set()
        merged: list[dict] = []
        for traj in all_raw:
            key = tuple(sorted(t["name"] for t in traj.get("tools", [])))
            if key and key not in seen_keys:
                seen_keys.add(key)
                merged.append(traj)

        # Re-assign sequential IDs
        for i, t in enumerate(merged, 1):
            t["id"] = i

        if not merged:
            logger.warning("[trajectory] no trajectory candidates after merge")
            ctx.update({
                "sampled_trajectories": [],
                "scored_trajectories": [],
                "filtered_trajectories": [],
                "tool_clusters": clusters,
            })
            return ctx

        logger.info(
            f"[trajectory] merged {len(merged)} unique candidates "
            f"(llm={len(llm_proposed)}, random={len(random_sampled)}, seeded={len(seeded)})"
        )

        # ------------------------------------------------------------------
        # 5. Score all candidates
        # ------------------------------------------------------------------
        logger.info(f"[trajectory] scoring {len(merged)} candidates")
        scores = self._score_trajectories(
            merged, tool_pool, model_name, base_url, api_key,
            min_tools=min_t,
            max_tools=max_t,
            max_tokens=max_tokens,
        )

        # ------------------------------------------------------------------
        # 6. Merge scores back + filter
        # ------------------------------------------------------------------
        merged_by_id = {t["id"]: t for t in merged}
        scored_trajectories: list[dict] = []
        for s in scores:
            tid = s.get("id")
            base = dict(merged_by_id.get(tid, {"id": tid, "tools": []}))
            base["score"] = s.get("score", 0)
            base["score_reason"] = s.get("reason", "")
            # Prefer score's task_hint over propose's task_hint if provided
            if s.get("task_hint"):
                base["task_hint"] = s["task_hint"]
            scored_trajectories.append(base)

        scored_ids = {t["id"] for t in scored_trajectories}
        for t in merged:
            if t["id"] not in scored_ids:
                scored_trajectories.append(dict(t, score=0, score_reason="not scored"))

        filtered_trajectories = [t for t in scored_trajectories if t.get("score", 0) >= threshold]
        logger.info(
            f"[trajectory] {len(filtered_trajectories)}/{len(scored_trajectories)} "
            f"passed threshold {threshold}"
        )

        self.display({"scored_trajectories": scored_trajectories,
                      "filtered_trajectories": filtered_trajectories}, console)

        ctx.update({
            "sampled_trajectories": merged,
            "scored_trajectories": scored_trajectories,
            "filtered_trajectories": filtered_trajectories,
            "tool_clusters": clusters,
        })
        return ctx

    def display(self, result: dict, console: Console) -> None:
        scored = result.get("scored_trajectories", [])
        filtered = result.get("filtered_trajectories", [])
        threshold = DEFAULT_THRESHOLD

        table = Table(title="Trajectory Scores", show_lines=True)
        table.add_column("ID", width=4, justify="center")
        table.add_column("Score", width=7, justify="center")
        table.add_column("Tools", style="cyan", min_width=30)
        table.add_column("Task Hint / Reason", style="white")

        for t in sorted(scored, key=lambda x: x.get("score", 0), reverse=True):
            score = t.get("score", 0)
            style = "green" if score >= threshold else "dim red"
            mark = "✓" if score >= threshold else "✗"
            tool_names = " → ".join(tool["name"] for tool in t.get("tools", []))
            hint = t.get("task_hint") or t.get("score_reason", "")
            table.add_row(str(t.get("id", "?")), f"[{style}]{mark} {score}[/{style}]", tool_names, hint)

        console.print(table)
        console.print(
            f"[bold green]{len(filtered)}[/bold green] / {len(scored)} "
            f"trajectory/ies passed threshold [bold]{threshold}[/bold]"
        )
