"""Multi-app task fusion via LLM.

Fuse compatible single-app tasks into unified multi-app workflows.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from loguru import logger


FUSION_PROMPT_TEMPLATE = """\
You are designing a multi-app task for a GUI automation benchmark.

You are given two single-app tasks that can potentially be combined into a natural multi-app workflow.

Task A (App: {app_a}):
Instruction: {instruction_a}
Result path: {result_a}
Guidance: {guidance_a}

Task B (App: {app_b}):
Instruction: {instruction_b}
Result path: {result_b}
Guidance: {guidance_b}

Reference examples from real multi-app tasks:

Example 1:
- Apps: file_manager + libreoffice_writer
- Instruction: "Copy the image 'photo.png' from Desktop and paste it into LibreOffice Writer. Save the document as 'report.docx' in Documents folder."
- Workflow: File operation → Document editing → Save

Example 2:
- Apps: pdf_viewer + chrome (Google Docs)
- Instruction: "Open the research paper 'ml_survey.pdf', extract the Introduction section text, and create a new Google Doc titled 'Introduction Summary' with that content."
- Workflow: Read/extract → Create document → Paste content

Example 3:
- Apps: gimp + file_manager
- Instruction: "Open 'receipt.jpg' in GIMP, convert it to PDF format, and save it to the 'Invoices' folder with filename 'receipt_2024.pdf'."
- Workflow: Image processing → Format conversion → File organization

Example 4:
- Apps: browser + libreoffice_calc
- Instruction: "Download the CSV file from the provided URL, open it in LibreOffice Calc, and create a bar chart showing monthly sales data. Save as 'sales_chart.ods'."
- Workflow: Download → Open/edit → Visualize → Save

Your task:
1. Design a NATURAL multi-app workflow that combines the two tasks
2. The workflow should feel like something a real user would do
3. Tasks should have a clear connection (information flow, parallel editing, or tool chain)

Return ONLY a JSON object (no markdown, no extra text):
{{
  "unified_instruction": "<natural task description from user perspective>",
  "workflow_rationale": "<1-2 sentences explaining why these tasks naturally combine>",
  "workflow_type": "<one of: information_flow, parallel_editing, tool_chain, aggregation>",
  "config_merge_strategy": "<one of: parallel, sequential>",
  "intermediate_files": ["<list of file paths that flow from task A to task B, if any>"],
  "feasibility_score": <float 0.0-1.0, how natural/realistic this workflow is>,
  "concerns": "<any potential issues with this combination, or empty string>"
}}

Scoring guidance:
- 1.0: Very natural workflow, tasks fit together seamlessly
- 0.8-0.9: Natural workflow, minor adjustments needed
- 0.6-0.7: Acceptable but somewhat contrived
- 0.4-0.5: Forced combination, tasks don't naturally connect
- 0.0-0.3: Incompatible or nonsensical combination

Config merge strategy:
- "parallel": Both apps can be launched simultaneously, tasks are independent or loosely coupled
- "sequential": Task B depends on Task A's output, must run after A completes
"""


def fuse_multi_app_tasks(
    task_combo: tuple[dict[str, Any], ...],
    *,
    model_name: str,
    api_key: str,
    base_url: str | None = None,
    temperature: float = 0.7,
) -> dict[str, Any]:
    """Fuse multiple single-app tasks into a unified multi-app task.

    Args:
        task_combo: Tuple of task packages to fuse (currently supports 2-app)
        model_name: LLM model name
        api_key: API key
        base_url: API base URL
        temperature: LLM temperature

    Returns:
        Fused multi-app task package with:
        - unified_instruction
        - merged_config
        - merged_evaluator
        - related_apps (list)
        - workflow metadata
    """
    if len(task_combo) != 2:
        raise NotImplementedError("Currently only supports 2-app fusion")

    task_a, task_b = task_combo

    # Build fusion prompt
    prompt = _build_fusion_prompt(task_a, task_b)

    # Call LLM
    fusion_result = _call_llm_for_fusion(
        prompt=prompt,
        model_name=model_name,
        api_key=api_key,
        base_url=base_url,
        temperature=temperature,
    )

    # Validate fusion result
    if fusion_result["feasibility_score"] < 0.5:
        logger.warning(
            f"Low feasibility score {fusion_result['feasibility_score']}: {fusion_result.get('concerns', '')}"
        )

    # Build merged task package
    merged_task = _build_merged_task_package(
        task_a=task_a,
        task_b=task_b,
        fusion_result=fusion_result,
    )

    return merged_task


def _build_fusion_prompt(task_a: dict[str, Any], task_b: dict[str, Any]) -> str:
    """Build LLM prompt for task fusion."""
    app_a = task_a.get("related_apps", ["unknown"])[0]
    app_b = task_b.get("related_apps", ["unknown"])[0]

    return FUSION_PROMPT_TEMPLATE.format(
        app_a=app_a,
        instruction_a=task_a.get("instruction", ""),
        result_a=task_a.get("result_vm_path", ""),
        guidance_a=_summarize_guidance(task_a.get("task_guidance", "")),
        app_b=app_b,
        instruction_b=task_b.get("instruction", ""),
        result_b=task_b.get("result_vm_path", ""),
        guidance_b=_summarize_guidance(task_b.get("task_guidance", "")),
    )


def _summarize_guidance(guidance: str, max_lines: int = 5) -> str:
    """Summarize task guidance for prompt (avoid token bloat)."""
    lines = guidance.strip().split("\n")
    if len(lines) <= max_lines:
        return guidance
    return "\n".join(lines[:max_lines]) + f"\n... ({len(lines) - max_lines} more lines)"


def _call_llm_for_fusion(
    prompt: str,
    model_name: str,
    api_key: str,
    base_url: str | None,
    temperature: float,
) -> dict[str, Any]:
    """Call LLM to generate fusion strategy."""
    import httpx

    url = (base_url or "https://api.openai.com/v1") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": 800,
    }

    try:
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            return _parse_fusion_response(content)
    except Exception as exc:
        logger.error(f"LLM call failed: {exc}")
        raise


def _parse_fusion_response(content: str) -> dict[str, Any]:
    """Parse LLM response into structured fusion result."""
    # Try to extract JSON block
    blocks = re.findall(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL)
    text = blocks[0] if blocks else content.strip()

    try:
        result = json.loads(text)
    except json.JSONDecodeError as exc:
        logger.error(f"Failed to parse LLM response: {exc}\nContent: {content}")
        raise

    # Validate required fields
    required = ["unified_instruction", "workflow_rationale", "workflow_type", "feasibility_score"]
    for field in required:
        if field not in result:
            raise ValueError(f"Missing required field: {field}")

    return result


def _build_merged_task_package(
    task_a: dict[str, Any],
    task_b: dict[str, Any],
    fusion_result: dict[str, Any],
) -> dict[str, Any]:
    """Build the final merged task package."""
    import uuid

    task_id = str(uuid.uuid4())
    app_a = task_a.get("related_apps", ["unknown"])[0]
    app_b = task_b.get("related_apps", ["unknown"])[0]

    merged = {
        "id": task_id,
        "source_task_ids": [task_a["id"], task_b["id"]],
        "related_apps": [app_a, app_b],
        "instruction": fusion_result["unified_instruction"],
        "workflow_type": fusion_result["workflow_type"],
        "workflow_rationale": fusion_result["workflow_rationale"],
        "feasibility_score": fusion_result["feasibility_score"],

        # Merge resources
        "seed_resources": [
            task_a.get("seed_resource", {}),
            task_b.get("seed_resource", {}),
        ],

        # Merge config
        "merged_config": _merge_config_steps(
            task_a=task_a,
            task_b=task_b,
            strategy=fusion_result.get("config_merge_strategy", "parallel"),
        ),

        # Merge evaluator
        "merged_evaluator": _merge_evaluators(task_a, task_b),

        # Result paths from both tasks
        "result_vm_paths": {
            app_a: task_a.get("result_vm_path", ""),
            app_b: task_b.get("result_vm_path", ""),
        },

        # Intermediate files (for information flow workflows)
        "intermediate_files": fusion_result.get("intermediate_files", []),

        # Metadata
        "source": "synthesis_multi_app",
        "concerns": fusion_result.get("concerns", ""),
    }

    return merged


def _merge_config_steps(
    task_a: dict[str, Any],
    task_b: dict[str, Any],
    strategy: str,
) -> list[dict[str, Any]]:
    """Merge config steps from two tasks.

    Strategy:
    - parallel: downloads first, then launches in parallel
    - sequential: all of A, then all of B
    """
    config_a = task_a.get("light_setup_spec", {}).get("pre_launch", [])
    config_b = task_b.get("light_setup_spec", {}).get("pre_launch", [])

    if strategy == "parallel":
        # Group by type
        downloads = [s for s in config_a + config_b if s.get("type") == "download"]
        launches = [s for s in config_a + config_b if s.get("type") == "launch"]
        others = [
            s for s in config_a + config_b
            if s.get("type") not in ("download", "launch")
        ]

        # Deduplicate downloads by URL
        downloads = _deduplicate_downloads(downloads)

        return downloads + others + launches

    elif strategy == "sequential":
        return config_a + config_b

    else:
        logger.warning(f"Unknown merge strategy: {strategy}, defaulting to parallel")
        return config_a + config_b


def _deduplicate_downloads(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove duplicate download steps (same URL)."""
    seen_urls = set()
    deduped = []

    for step in steps:
        if step.get("type") != "download":
            deduped.append(step)
            continue

        url = step.get("parameters", {}).get("url", "")
        if url not in seen_urls:
            seen_urls.add(url)
            deduped.append(step)
        else:
            logger.debug(f"Skipping duplicate download: {url}")

    return deduped


def _merge_evaluators(task_a: dict[str, Any], task_b: dict[str, Any]) -> dict[str, Any]:
    """Merge evaluators from two tasks.

    Uses AND logic: both tasks must complete successfully.
    Can be changed to OR logic for partial reward in future.
    """
    eval_a = task_a.get("evaluator", {})
    eval_b = task_b.get("evaluator", {})

    # Handle case where one or both evaluators are missing
    if not eval_a:
        return eval_b
    if not eval_b:
        return eval_a

    # Merge into multi-function evaluator
    merged = {
        "func": [eval_a.get("func"), eval_b.get("func")],
        "conj": "and",  # Both must pass
        "result": [eval_a.get("result"), eval_b.get("result")],
        "expected": [eval_a.get("expected"), eval_b.get("expected")],
        "options": {
            **eval_a.get("options", {}),
            **eval_b.get("options", {}),
        },
    }

    return merged


def batch_fuse_tasks(
    task_combos: list[tuple[dict[str, Any], ...]],
    *,
    model_name: str,
    api_key: str,
    base_url: str | None = None,
    temperature: float = 0.7,
    min_feasibility: float = 0.6,
) -> list[dict[str, Any]]:
    """Batch fuse multiple task combinations.

    Args:
        task_combos: List of task tuples to fuse
        model_name: LLM model name
        api_key: API key
        base_url: API base URL
        temperature: LLM temperature
        min_feasibility: Minimum feasibility score to keep

    Returns:
        List of successfully fused multi-app tasks (filtered by feasibility)
    """
    fused_tasks = []

    for i, combo in enumerate(task_combos):
        logger.info(f"Fusing combo {i+1}/{len(task_combos)}")

        try:
            fused = fuse_multi_app_tasks(
                task_combo=combo,
                model_name=model_name,
                api_key=api_key,
                base_url=base_url,
                temperature=temperature,
            )

            # Filter by feasibility
            if fused["feasibility_score"] >= min_feasibility:
                fused_tasks.append(fused)
                logger.info(
                    f"  ✓ Feasibility {fused['feasibility_score']:.2f}: {fused['instruction'][:80]}..."
                )
            else:
                logger.warning(
                    f"  ✗ Low feasibility {fused['feasibility_score']:.2f}, skipping"
                )

        except Exception as exc:
            logger.error(f"Failed to fuse combo {i+1}: {exc}")
            continue

    logger.info(f"Successfully fused {len(fused_tasks)}/{len(task_combos)} combos")
    return fused_tasks
