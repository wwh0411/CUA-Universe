"""VLM-as-Judge for trajectory evaluation.

Given a task instruction and the execution trajectory (actions + CLI outputs),
calls a VLM to score task completion and provide reasoning.

Supports multimodal judging with screenshots (first + last + evenly sampled).
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
from typing import Optional

import httpx
from loguru import logger


_JUDGE_SYSTEM_PROMPT = """\
You are a task completion evaluator for a GUI automation agent operating a desktop application.

You will be given:
1. A task instruction describing what the agent should accomplish
2. The execution trajectory showing actions taken and their results
3. Screenshots from the execution in chronological order

Your job is to judge whether the task was completed successfully.

How to read the screenshots:
- The first screenshot is only the earliest available visual baseline. Do not treat it as the result.
- Middle screenshots are context for how the state changed over time.
- The final screenshot is the primary visual evidence for task completion.
- If the trajectory says an edit/export succeeded but the final screenshot or final artifact evidence does not show it, score conservatively.
- If the final screenshot is blank, stale, still in a menu/dialog, or appears unchanged from the baseline, do not give high credit for visual tasks.
- For file-based editing tasks where the instruction says the exported file/project is the scored artifact, treat successful CLI output and exported artifact evidence as authoritative for file contents. Desktop application screenshots may be stale because many apps do not auto-refresh after external file edits; do not penalize missing GUI refresh when the trajectory provides structured CLI evidence that the exported artifact contains the requested edits.
- For Kdenlive specifically, the `.kdenlive` XML project is the scored artifact. A running Kdenlive GUI may not show CLI edits until reopened. Judge title tracks, filters, trims, and export completion from CLI outputs/project evidence first; use screenshots only as supplemental context unless the task explicitly required manipulating the live GUI preview.

Scoring guidelines:
- 1.0: Task fully completed, all requirements met, visual confirmation matches expectations
- 0.7-0.9: Task mostly completed, minor issues (e.g. slightly wrong values, visual looks close)
- 0.4-0.6: Task partially completed (some steps done, others missing or wrong)
- 0.1-0.3: Task barely started or mostly failed
- 0.0: Task not completed at all, or agent timed out without meaningful progress

When evaluating, consider:
- Did CLI commands succeed (rc=0) and produce expected output?
- Does the final screenshot show the expected visual result?
- Compared with the baseline screenshot, are the requested changes visible in the final screenshot?
- Were all sub-tasks in the instruction addressed?
- Did the agent reach a terminal state (DONE) or time out?
- For export tasks: was the export command executed successfully?
- For visual tasks: does the final screenshot show the expected appearance?

Respond with ONLY a JSON object (no markdown, no extra text):
{"score": <float 0.0-1.0>, "reason": "<brief explanation of what was/wasn't completed>"}"""


_JUDGE_USER_TEMPLATE = """\
# Task Instruction
{instruction}

# Execution Trajectory
{evidence}"""


# ---------------------------------------------------------------------------
# Evidence builder
# ---------------------------------------------------------------------------

def build_evidence(traj_entries: list[dict], max_steps: Optional[int] = None) -> str:
    """Build a text summary of the trajectory for the judge.

    Keeps action + cli_output, drops screenshots/thoughts to save tokens.
    """
    lines = []
    entries = traj_entries if max_steps is None else traj_entries[:max_steps]

    for entry in entries:
        step = entry.get("step_num", "?")
        action = entry.get("action", "")
        done = entry.get("done", False)

        # Format action
        if action.startswith("__CLI__:"):
            cli_cmd = action[len("__CLI__:"):]
            rc = entry.get("cli_rc", "?")
            output = entry.get("cli_output", "").strip()
            # Truncate long outputs, but keep enough structured JSON for file-based evidence.
            if len(output) > 1200:
                output = output[:1200] + "... [truncated]"
            lines.append(f"Step {step} [CLI]: {cli_cmd}")
            lines.append(f"  → rc={rc}, output: {output}")
        elif action in ("DONE", "FAIL"):
            lines.append(f"Step {step}: Agent terminated with {action}")
        elif action == "WAIT":
            lines.append(f"Step {step}: WAIT")
        elif "pyautogui" in action:
            # Summarize GUI action concisely
            gui_summary = _summarize_gui_action(action)
            lines.append(f"Step {step} [GUI]: {gui_summary}")
        else:
            lines.append(f"Step {step}: {action[:100]}")

        if done:
            break

    # Add terminal state info
    if entries and not entries[-1].get("done", False):
        lines.append(f"\n[Agent reached max steps ({len(entries)}) without completing]")

    return "\n".join(lines)


def _summarize_gui_action(action: str) -> str:
    """Summarize a pyautogui action into a readable one-liner."""
    # Extract key operations
    ops = []
    if "click(" in action:
        ops.append("click")
    if "doubleClick(" in action:
        ops.append("double-click")
    if "rightClick(" in action:
        ops.append("right-click")
    if "typewrite(" in action:
        m = re.search(r'typewrite\(["\'](.+?)["\']', action)
        if m:
            ops.append(f'type "{m.group(1)[:40]}"')
        else:
            ops.append("typewrite")
    if "hotkey(" in action or "keyDown(" in action:
        keys = re.findall(r"key(?:Down|Up)\(['\"](\w+)['\"]", action)
        if keys:
            ops.append(f"keys: {'+'.join(keys[:4])}")
        else:
            ops.append("hotkey")
    if "scroll(" in action:
        ops.append("scroll")
    if "sleep(" in action and not ops:
        ops.append("sleep")

    return ", ".join(ops) if ops else action[:80]


# ---------------------------------------------------------------------------
# Screenshot sampling
# ---------------------------------------------------------------------------

def _sample_screenshots(
    screenshots_dir: str,
    traj_entries: list[dict],
    max_images: int = 7,
) -> list[str]:
    """Sample screenshots with emphasis on the final state.

    For the default max_images=7, this keeps:
    - the earliest screenshot as baseline,
    - the final 3 screenshots as end-state context,
    - evenly sampled middle screenshots for the remaining slots.

    Returns list of absolute file paths.
    """
    # Collect all screenshot files in order
    screenshot_files = []
    for entry in traj_entries:
        fname = entry.get("screenshot_file", "")
        if fname:
            path = os.path.join(screenshots_dir, fname)
            if os.path.exists(path):
                screenshot_files.append(path)

    if not screenshot_files:
        return []

    n = len(screenshot_files)
    if n <= max_images:
        return screenshot_files

    if max_images <= 3:
        return screenshot_files[-max_images:]

    # Always reserve earliest baseline + final 3 screenshots when possible.
    final_start = max(0, n - 3)
    reserved = {0, *range(final_start, n)}
    remaining_slots = max_images - len(reserved)

    middle_candidates = [idx for idx in range(1, final_start) if idx not in reserved]
    middle_indices = []
    if remaining_slots > 0 and middle_candidates:
        if len(middle_candidates) <= remaining_slots:
            middle_indices = middle_candidates
        else:
            step = (len(middle_candidates) - 1) / max(1, remaining_slots - 1)
            for i in range(remaining_slots):
                middle_indices.append(middle_candidates[int(round(i * step))])

    indices = sorted(reserved.union(middle_indices))

    # Deduplicate while preserving order
    seen = set()
    result = []
    for idx in indices:
        if idx not in seen:
            seen.add(idx)
            result.append(screenshot_files[idx])

    return result


def _encode_image(path: str) -> str:
    """Read and base64-encode an image file."""
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")


# ---------------------------------------------------------------------------
# VLM Judge call
# ---------------------------------------------------------------------------

def _is_ark_endpoint(base_url: str) -> bool:
    """Return whether a base URL targets Volcengine Ark's v3 API."""
    return "ark.cn-beijing.volces.com/api/v3" in (base_url or "").lower()


def _uses_responses_payload(model: str, base_url: str = "") -> bool:
    """Return whether this model requires Responses-style request bodies.

    Ark exposes a Responses endpoint, but Seed can consume its whole Responses
    output budget in hidden reasoning before emitting the final JSON verdict.
    Seed judging therefore stays on Ark Chat Completions, matching rollout.
    """
    normalized = (model or "").lower()
    return normalized.startswith("azure.gpt-5") or normalized.startswith("gpt-5")


def _supports_custom_temperature(model: str) -> bool:
    """Return whether the judge model accepts explicit non-default temperature."""
    normalized = (model or "").lower()
    return "gpt-5.5" not in normalized


def _response_output_text(data: dict) -> str:
    """Extract text from either Chat Completions or Responses-style responses."""
    choices = data.get("choices")
    if choices:
        return str(choices[0].get("message", {}).get("content", "")).strip()

    if data.get("output_text"):
        return str(data["output_text"]).strip()

    parts: list[str] = []
    for item in data.get("output", []) or []:
        for content in item.get("content", []) or []:
            if content.get("type") in ("output_text", "text"):
                parts.append(str(content.get("text", "")))
    return "".join(parts).strip()


def _build_chat_messages(text_content: str, screenshot_paths: list[str]) -> list[dict]:
    if not screenshot_paths:
        user_content = text_content
    else:
        user_content = [{"type": "text", "text": text_content + _screenshot_section_intro(len(screenshot_paths))}]
        for i, path in enumerate(screenshot_paths):
            img_b64 = _encode_image(path)
            user_content.append({"type": "text", "text": _screenshot_label(i, len(screenshot_paths), path)})
            user_content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{img_b64}"},
            })

    return [
        {"role": "system", "content": _JUDGE_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def _build_responses_input(text_content: str, screenshot_paths: list[str]) -> list[dict]:
    content = [{"type": "input_text", "text": text_content + _screenshot_section_intro(len(screenshot_paths))}]
    for i, path in enumerate(screenshot_paths):
        img_b64 = _encode_image(path)
        content.append({"type": "input_text", "text": _screenshot_label(i, len(screenshot_paths), path)})
        content.append({
            "type": "input_image",
            "image_url": f"data:image/png;base64,{img_b64}",
        })
    return [{"role": "user", "content": content}]


def _screenshot_section_intro(count: int) -> str:
    return (
        "\n\n# Screenshots\n"
        f"The following {count} screenshot(s) are sampled from the trajectory and are ordered from earliest to latest. "
        "Use the earliest screenshot only as baseline/context. The final 3 screenshots, when present, show the end-state context. "
        "Use the FINAL screenshot as the main visual evidence for scoring.\n"
    )


def _screenshot_label(index: int, total: int, path: str) -> str:
    fname = os.path.basename(path)
    step_match = re.search(r"step_(\d+)", fname)
    step_text = f", trajectory step {step_match.group(1)}" if step_match else ""

    if total == 1:
        role = "ONLY AVAILABLE SCREENSHOT / FINAL VISUAL STATE"
    elif index == 0:
        role = "EARLIEST SCREENSHOT / BASELINE ONLY"
    elif index == total - 1:
        role = "FINAL SCREENSHOT / PRIMARY EVIDENCE FOR SCORE"
    elif index >= max(1, total - 3):
        role = "END-STATE CONTEXT / ONE OF THE FINAL 3 SCREENSHOTS"
    else:
        role = "MIDDLE SCREENSHOT / CONTEXT ONLY"

    return f"[Screenshot {index + 1} of {total}: {role}{step_text}, file={fname}]"

def vlm_judge_trajectory(
    instruction: str,
    traj_entries: list[dict],
    model: str,
    api_key: str,
    base_url: str,
    screenshots_dir: str = "",
    max_images: int = 7,
    max_retries: int = 5,
    temperature: float = 0.1,
) -> tuple[float, str, dict]:
    """Call VLM to judge a trajectory. Returns (score, reason).

    If screenshots_dir is provided, samples screenshots and includes them
    as images in the multimodal message.
    """
    evidence = build_evidence(traj_entries)

    # Build user message content (multimodal if screenshots available)
    text_content = _JUDGE_USER_TEMPLATE.format(
        instruction=instruction,
        evidence=evidence,
    )

    if screenshots_dir and os.path.isdir(screenshots_dir):
        screenshot_paths = _sample_screenshots(screenshots_dir, traj_entries, max_images)
    else:
        screenshot_paths = []

    use_responses_payload = _uses_responses_payload(model, base_url)
    use_ark_chat = _is_ark_endpoint(base_url) and not use_responses_payload
    if use_responses_payload:
        payload = {
            "model": model,
            "instructions": _JUDGE_SYSTEM_PROMPT,
            "input": _build_responses_input(text_content, screenshot_paths),
            "max_output_tokens": 512,
        }
    else:
        payload = {
            "model": model,
            "messages": _build_chat_messages(text_content, screenshot_paths),
            # Ark Seed shares this budget between hidden reasoning and final
            # text. A 512/3072 Responses budget regularly ends before JSON.
            "max_tokens": 4096 if use_ark_chat else 512,
        }
        if use_ark_chat:
            payload["reasoning_effort"] = "low"
        if _supports_custom_temperature(model):
            payload["temperature"] = temperature

    for attempt in range(max_retries):
        try:
            with httpx.Client(timeout=300, verify=False, trust_env=False) as client:
                endpoint = "responses" if use_responses_payload else "chat/completions"
                resp = client.post(
                    f"{base_url.rstrip('/')}/{endpoint}",
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {api_key}",
                    },
                    json=payload,
                )

            if resp.status_code != 200:
                logger.warning(f"[vlm_judge] HTTP {resp.status_code}: {resp.text[:200]}")
                time.sleep(2)
                continue

            data = resp.json()
            content = _response_output_text(data)
            score, reason = _parse_judge_response(content)
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            return score, reason, usage

        except Exception as e:
            logger.warning(f"[vlm_judge] attempt {attempt+1} failed: {e}")
            time.sleep(2)

    return 0.0, "VLM judge failed after retries", {}


def _parse_judge_response(content: str) -> tuple[float, str]:
    """Parse the judge's JSON response, handling common formatting issues."""
    # Strip markdown code fences if present
    content = re.sub(r"^```(?:json)?\s*", "", content)
    content = re.sub(r"\s*```$", "", content)
    content = content.strip()

    try:
        result = json.loads(content)
        score = float(result.get("score", 0.0))
        reason = str(result.get("reason", ""))
        return max(0.0, min(1.0, score)), reason
    except (json.JSONDecodeError, ValueError, TypeError):
        # Try to extract score from text
        m = re.search(r'"score"\s*:\s*([\d.]+)', content)
        if m:
            score = max(0.0, min(1.0, float(m.group(1))))
            m2 = re.search(r'"reason"\s*:\s*"([^"]*)"', content)
            reason = m2.group(1) if m2 else "parse error"
            return score, reason
        logger.warning(f"[vlm_judge] failed to parse response: {content[:200]}")
        return 0.0, f"parse error: {content[:100]}"


# ---------------------------------------------------------------------------
# Offline batch judge (for re-scoring existing rollout results)
# ---------------------------------------------------------------------------

def judge_rollout_dir(
    rollout_dir: str,
    task_dir: str,
    model: str,
    api_key: str,
    base_url: str,
    output_file: Optional[str] = None,
    max_images: int = 7,
    result_name: str = "vlm_judge.json",
    parallel: int = 8,
) -> list[dict]:
    """Judge all trajectories in a rollout output directory.

    Reads traj.jsonl from each attempt, loads instruction from task_package.json,
    includes sampled screenshots, and writes results to vlm_judge.json in each attempt dir.

    Returns list of {task, attempt, score, reason} dicts.
    """
    import glob

    results = []
    # Find all traj.jsonl files
    traj_files = sorted(glob.glob(
        os.path.join(rollout_dir, "**/traj.jsonl"), recursive=True
    ))

    from concurrent.futures import ThreadPoolExecutor, as_completed

    def _judge_one(traj_path):
        attempt_dir = os.path.dirname(traj_path)
        parts = attempt_dir.split(os.sep)
        seed_id = parts[-3]
        chain_name = parts[-2]
        attempt_name = parts[-1]

        judge_path = os.path.join(attempt_dir, result_name)
        if os.path.exists(judge_path):
            with open(judge_path, encoding="utf-8") as f:
                return json.load(f)

        pkg_path = os.path.join(task_dir, seed_id, chain_name, "task_package.json")
        if not os.path.exists(pkg_path):
            pkgs = glob.glob(os.path.join(task_dir, seed_id, chain_name, "task_package*.json"))
            pkg_path = pkgs[0] if pkgs else None
        if not pkg_path or not os.path.exists(pkg_path):
            logger.warning(f"[vlm_judge] no task_package for {seed_id}/{chain_name}")
            return None

        with open(pkg_path, encoding="utf-8") as f:
            pkg = json.load(f)
        instruction = pkg.get("instruction", "")

        traj_entries = []
        with open(traj_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    traj_entries.append(json.loads(line))
        if not traj_entries:
            return None

        screenshots_dir = os.path.join(attempt_dir, "screenshots")
        score, reason, usage = vlm_judge_trajectory(
            instruction=instruction,
            traj_entries=traj_entries,
            model=model,
            api_key=api_key,
            base_url=base_url,
            screenshots_dir=screenshots_dir,
            max_images=max_images,
        )
        judge_result = {
            "task": f"{seed_id}/{chain_name}",
            "attempt": attempt_name,
            "vlm_score": score,
            "vlm_reason": reason,
            "model": model,
            "with_screenshots": bool(os.path.isdir(screenshots_dir)),
            "max_images": max_images,
            "usage": usage,
        }
        with open(judge_path, "w", encoding="utf-8") as f:
            json.dump(judge_result, f, ensure_ascii=False, indent=2)
        logger.info(f"[vlm_judge] {seed_id}/{chain_name}/{attempt_name}: {score:.2f} — {reason[:60]}")
        return judge_result

    with ThreadPoolExecutor(max_workers=parallel) as pool:
        futures = {pool.submit(_judge_one, tp): tp for tp in traj_files}
        for fut in as_completed(futures):
            r = fut.result()
            if r:
                results.append(r)

    # Write summary
    if output_file:
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)

    return results


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Re-score rollout trajectories with a VLM judge.")
    parser.add_argument("--rollout-dir", required=True, help="Rollout output directory containing **/traj.jsonl.")
    parser.add_argument("--task-dir", required=True, help="Task package directory matching seed_id/chain_name/task_package.json.")
    parser.add_argument("--model", default="azure.gpt-5.2-2025-12-11", help="Judge model name.")
    parser.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"))
    parser.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY", "") or os.environ.get("KIMI_API_KEY", ""))
    parser.add_argument("--output-file", default="", help="Summary JSON path. Defaults to <rollout-dir>/vlm_judge_results.json.")
    parser.add_argument("--result-name", default="vlm_judge.json", help="Per-attempt result filename.")
    parser.add_argument("--max-images", type=int, default=7, help="Maximum sampled screenshots per trajectory.")
    parser.add_argument("--parallel", type=int, default=8, help="Number of parallel judge workers.")
    args = parser.parse_args()

    if not args.api_key:
        raise SystemExit("--api-key or OPENAI_API_KEY/KIMI_API_KEY is required")

    output_file = args.output_file or os.path.join(args.rollout_dir, "vlm_judge_results.json")
    results = judge_rollout_dir(
        rollout_dir=args.rollout_dir,
        task_dir=args.task_dir,
        model=args.model,
        api_key=args.api_key,
        base_url=args.base_url,
        output_file=output_file,
        max_images=args.max_images,
        result_name=args.result_name,
        parallel=args.parallel,
    )

    scores = [r["vlm_score"] for r in results]
    print(f"Total judged: {len(results)}")
    if scores:
        print(f"Mean VLM score: {sum(scores) / len(scores):.3f}")
        print(f"Score=1.0: {sum(1 for s in scores if s == 1.0)}")
        print(f"Score>=0.7: {sum(1 for s in scores if s >= 0.7)}")
        print(f"Score>=0.5: {sum(1 for s in scores if s >= 0.5)}")
        print(f"Score=0: {sum(1 for s in scores if s == 0)}")
    print(f"Wrote {output_file}")


if __name__ == "__main__":
    main()
