"""Setup verification for synthesized file-based tasks.

Three-stage verification:
  Stage A: Static validation (no VM needed)
  Stage B: VM setup + agent review (8 steps, multimodal)
  Stage C: Verifier dry-run on VM
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from loguru import logger
from rich.console import Console

from task_weave.synthesis.pipeline import call_llm_message
from task_weave.synthesis.explore.introspection import (
    build_prepare_glb_shell,
    default_vm_seed_paths,
    prepare_seed_on_vm,
)
from task_weave.synthesis.seed_manifest import SeedRecord
from task_weave.synthesis.synthesize.validation import (
    validate_light_setup_spec,
    validate_task_package,
)


# Known CLI tool names that LLMs incorrectly use as binary names.
# Maps the wrong subprocess name to the correct cli-anything-zotero subcommand.
_CLI_TOOL_FIXES = {
    "zotero_item_list": ["cli-anything-zotero", "item", "list"],
    "zotero_item_find": ["cli-anything-zotero", "item", "find"],
    "zotero_item_get": ["cli-anything-zotero", "item", "get"],
    "zotero_item_export": ["cli-anything-zotero", "item", "export"],
    "zotero_item_citation": ["cli-anything-zotero", "item", "citation"],
    "zotero_item_bibliography": ["cli-anything-zotero", "item", "bibliography"],
    "zotero_collection_list": ["cli-anything-zotero", "collection", "list"],
    "zotero_collection_find": ["cli-anything-zotero", "collection", "find"],
    "zotero_collection_create": ["cli-anything-zotero", "collection", "create"],
    "zotero_collection_items": ["cli-anything-zotero", "collection", "items"],
    "zotero_tag_list": ["cli-anything-zotero", "tag", "list"],
    "zotero_tag_items": ["cli-anything-zotero", "tag", "items"],
    "zotero_note_add": ["cli-anything-zotero", "note", "add"],
    "zotero_search_items": ["cli-anything-zotero", "search", "items"],
    "zotero_style_list": ["cli-anything-zotero", "style", "list"],
    "zotero_app_ping": ["cli-anything-zotero", "app", "ping"],
    "zotero_import_file": ["cli-anything-zotero", "import", "file"],
}


def _try_fix_cli_commands(verifier_code: str) -> str:
    """Replace incorrect CLI binary names with correct cli-anything-zotero format.

    LLMs often generate subprocess.run(['zotero_item_list', ...]) but the actual
    binary is cli-anything-zotero with subcommands.
    """
    fixed = verifier_code
    for wrong_name, correct_parts in _CLI_TOOL_FIXES.items():
        # Fix subprocess.run(['zotero_item_list', arg1, ...])
        # Replace the single wrong binary with the correct multi-part command
        pattern = re.compile(
            r"\[(['\"])" + re.escape(wrong_name) + r"\1"
        )
        if pattern.search(fixed):
            replacement = "[" + ", ".join(f"'{p}'" for p in correct_parts)
            fixed = pattern.sub(replacement, fixed)
    return fixed


@dataclass
class SetupReviewResult:
    """Structured output from setup verification."""

    status: Literal["pass", "needs_revision", "fail"] = "fail"

    # Stage A
    static_errors: list[str] = field(default_factory=list)
    static_warnings: list[str] = field(default_factory=list)

    # Stage B
    setup_ok: bool = False
    setup_screenshot: str = ""
    instruction_issues: list[dict[str, str]] = field(default_factory=list)

    # Stage C
    verifier_executed: bool = False
    verifier_runs: bool = False
    verifier_baseline_score: float = -1.0
    verifier_error: str = ""

    # Revision suggestions
    revised_instruction: str | None = None
    revised_task_guidance: str | None = None
    revision_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "static_errors": self.static_errors,
            "static_warnings": self.static_warnings,
            "setup_ok": self.setup_ok,
            "setup_screenshot": self.setup_screenshot,
            "instruction_issues": self.instruction_issues,
            "verifier_executed": self.verifier_executed,
            "verifier_runs": self.verifier_runs,
            "verifier_baseline_score": self.verifier_baseline_score,
            "verifier_error": self.verifier_error,
            "revised_instruction": self.revised_instruction,
            "revised_task_guidance": self.revised_task_guidance,
            "revision_reason": self.revision_reason,
        }


# ---------------------------------------------------------------------------
# Stage A: Static Validation
# ---------------------------------------------------------------------------


def verify_static(task_package: dict[str, Any]) -> SetupReviewResult:
    """Run static checks on a task package (no VM needed)."""
    result = SetupReviewResult()

    # Existing schema validation
    schema_errors = validate_task_package(task_package)
    result.static_warnings.extend(schema_errors)

    # Verifier compile check
    verifier_code = task_package.get("verifier_code", "")
    if isinstance(verifier_code, str) and verifier_code.strip():
        try:
            compile(verifier_code, "<verifier>", "exec")
        except SyntaxError as exc:
            result.static_errors.append(f"verifier_code has syntax error: {exc}")

    # Check verifier has verify() entrypoint
    if isinstance(verifier_code, str) and "def verify(" not in verifier_code:
        result.static_errors.append("verifier_code missing 'def verify(' entrypoint")

    # Check result_vm_path consistency
    result_vm_path = task_package.get("result_vm_path", "")
    instruction = task_package.get("instruction", "")
    if result_vm_path and instruction:
        filename = Path(result_vm_path).name.lower()
        if "export" in instruction.lower() and filename not in instruction.lower():
            result.static_warnings.append(
                f"instruction mentions export but doesn't name the output file '{filename}'"
            )

    # Determine status from static alone
    if result.static_errors:
        result.status = "fail"
    elif result.static_warnings:
        result.status = "needs_revision"
    else:
        result.status = "pass"

    return result


# ---------------------------------------------------------------------------
# Stage B: VM Setup Review Agent
# ---------------------------------------------------------------------------

REVIEW_SYSTEM_PROMPT = """\
You are a quality reviewer for Blender automation benchmark tasks.

You are looking at a Blender window that has just been set up with a seed file.
Your job is to verify whether the following task instruction can be accomplished
starting from this exact screen state.

Task Instruction:
{instruction}

Task Guidance:
{task_guidance}

Tool Chain (operations the task requires):
{tool_chain}

Seed Metadata:
{seed_metadata}

Verifier Code (what will be checked after task completion):
{verifier_code}

Blend file path: {blend_file}

Available CLI Tools (formal task interface):
{cli_tools}

{bpy_reference_section}

Check these aspects:
1. TARGET VISIBILITY: Are objects/materials/collections mentioned in the instruction
   actually visible or reachable in the current Outliner/Properties/Viewport?
2. OPERATION FEASIBILITY: Can the described operations (menu paths, panels, shortcuts)
   be performed from the current workspace/mode state?
3. NAMING ACCURACY: Do the names in the instruction match what's actually shown in the UI?
4. SPECIFICITY: Is the instruction specific enough for an agent to execute unambiguously?
5. VERIFIER LOGIC: Does the verifier check properties consistent with what the instruction asks?
6. CLI FEASIBILITY: If the task guidance contains project CLI tool commands such as
   `object_set ...`, `material_create ...`, or `export_gltf ...`, treat those aliases as
   the official supported task interface. Check whether the referenced object/material names,
   parameters, and output paths are correct for this seed and whether the command matches an
   available CLI tool usage pattern.

Important guidance-review rule:
- Do NOT rewrite valid project CLI aliases into raw `bpy` code or full
  `blender -b --python-expr ...` commands just because they are not standard Blender shell
  commands. Alias CLI commands listed in Available CLI Tools are valid and preferred as
  agent-facing guidance.
- Only suggest revising CLI guidance when the alias itself is wrong for this task
  (wrong tool name, wrong params, wrong target object/material/path, unsupported command,
  or missing critical step).

A screenshot of the current Blender state is provided with each message — you always
see the latest screen. You have up to 8 actions. Available action types:
- shell: Run a shell command. You can use `blender -b {blend_file} --python-expr "import bpy; \
..."` to precisely inspect scene contents (object names, materials, transforms, etc.) — \
this is more reliable than reading the GUI screenshot. You can also run read-only commands \
like ls, cat, wmctrl -l.
- gui: Perform a GUI action to explore (e.g., click Outliner to expand, switch workspace)
- decide: Output your final JSON verdict

For each action, respond with:
##Type: <action_type>
##Command: <command for shell, or pyautogui code for gui>
##Reasoning: <why you're taking this action>

When ready to decide, use:
##Type: decide
##Verdict:
```json
{{
  "status": "pass" | "needs_revision" | "fail",
  "setup_ok": true/false,
  "instruction_issues": [
    {{
      "severity": "error" | "warning",
      "aspect": "target_visibility" | "operation_path" | "naming" | "specificity" | "verifier_logic" | "cli_feasibility",
      "description": "what's wrong",
      "suggestion": "how to fix it"
    }}
  ],
  "revised_instruction": "rewritten instruction if needed, else null",
  "revised_task_guidance": "rewritten guidance if needed, else null",
  "revision_reason": "why revision is needed"
}}
```
"""


def _format_tool_chain_for_review(tool_chain: list[dict]) -> str:
    if not tool_chain:
        return "(none)"
    return "\n".join(
        f"  {i+1}. {t.get('name', '?')} — {t.get('description', '')}"
        for i, t in enumerate(tool_chain)
    )


def _format_cli_tools_for_review(cli_tools: list[dict[str, Any]] | None) -> str:
    if not cli_tools:
        return "(none)"
    lines: list[str] = []
    for tool in cli_tools:
        name = tool.get("name", "?")
        usage = tool.get("usage", "")
        desc = tool.get("description", "")
        if usage:
            lines.append(f"- {name}: {desc} | {usage}")
        else:
            lines.append(f"- {name}: {desc}")
    return "\n".join(lines)


def _parse_agent_action(response: str) -> dict[str, str]:
    """Parse agent response into type/command/reasoning."""
    action_type = ""
    command = ""
    reasoning = ""
    verdict = ""

    type_match = re.search(r"##Type:\s*(\w+)", response)
    if type_match:
        action_type = type_match.group(1).strip().lower()

    cmd_match = re.search(r"##Command:\s*(.*?)(?=##|\Z)", response, re.DOTALL)
    if cmd_match:
        command = cmd_match.group(1).strip()

    reason_match = re.search(r"##Reasoning:\s*(.*?)(?=##|\Z)", response, re.DOTALL)
    if reason_match:
        reasoning = reason_match.group(1).strip()

    verdict_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", response, re.DOTALL)
    if verdict_match:
        verdict = verdict_match.group(1).strip()

    return {
        "type": action_type,
        "command": command,
        "reasoning": reasoning,
        "verdict": verdict,
    }


def _parse_verdict(text: str) -> dict[str, Any] | None:
    """Parse JSON verdict from agent response."""
    # Try fenced JSON block first
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        try:
            return json.loads(fenced.group(1))
        except json.JSONDecodeError:
            pass
    # Try direct json.loads (for raw JSON strings from review_log)
    text_stripped = text.strip()
    if text_stripped.startswith("{"):
        try:
            return json.loads(text_stripped)
        except json.JSONDecodeError:
            pass
    # Try finding JSON with "status" key (greedy to handle nested braces)
    json_match = re.search(r"\{.*\"status\".*\}", text, re.DOTALL)
    if json_match:
        try:
            return json.loads(json_match.group(0))
        except json.JSONDecodeError:
            pass
    return None


def run_setup_review(
    *,
    task_package: dict[str, Any],
    seed: SeedRecord,
    vm,  # VMHandle
    model_name: str,
    api_key: str,
    base_url: str | None = None,
    max_steps: int = 8,
    log_dir: str | None = None,
    task_dir: str | Path | None = None,
    console: Console | None = None,
    adapter=None,  # Optional[AppAdapter]
) -> SetupReviewResult:
    """Run full setup verification: Stage A (static) + Stage B (VM review) + Stage C (verifier)."""
    console = console or Console()

    # Determine artifact output directory (prefer task_dir over log_dir)
    artifact_dir: Path | None = None
    if task_dir:
        artifact_dir = Path(task_dir) / "verification"
        artifact_dir.mkdir(parents=True, exist_ok=True)
    elif log_dir:
        artifact_dir = Path(log_dir)
        artifact_dir.mkdir(parents=True, exist_ok=True)

    screenshot_counter = 0

    # --- Stage A ---
    result = verify_static(task_package)
    if result.static_errors:
        logger.warning(f"[setup_verifier] Stage A failed: {result.static_errors}")
        return result

    # --- Stage B: execute setup on VM ---
    logger.info("[setup_verifier] Stage B: executing setup on VM")
    try:
        paths = prepare_seed_on_vm(vm, seed, adapter=adapter)
        # Use adapter's live setup spec (may have been updated since task synthesis)
        if adapter and hasattr(adapter, "build_light_setup_spec"):
            setup_spec = adapter.build_light_setup_spec(seed)
        else:
            setup_spec = task_package.get("light_setup_spec", {})
        app_launch = setup_spec.get("app_launch", {})

        # Execute pre_launch commands (e.g. enable Local API before app starts)
        pre_launch = app_launch.get("pre_launch", [])
        for cmd in pre_launch:
            if cmd:
                out = vm.shell(cmd, wait=5.0)
                if not out.get("ok"):
                    logger.warning(f"[setup_verifier] pre_launch cmd failed: {cmd} → {out.get('stderr', '')[:200]}")
                time.sleep(2)

        launch_cmd = app_launch.get("command", [])
        if isinstance(launch_cmd, list):
            launch_cmd = " ".join(launch_cmd)
        if launch_cmd:
            vm.shell(f"nohup bash -c 'DISPLAY=:0 {launch_cmd}' >/dev/null 2>&1 &", wait=0)
            launch_wait = adapter.get_app_launch_wait() if adapter else 10.0
            time.sleep(launch_wait)
            # Fit diagram to window so the review agent sees the content.
            if adapter and adapter.__class__.__name__ == "DrawioAdapter":
                vm.shell("DISPLAY=:0 xdotool key ctrl+shift+h", wait=2.0)
                time.sleep(1.0)

        # Execute post_launch commands (e.g. import seed file into app)
        post_launch = app_launch.get("post_launch", [])
        if post_launch:
            # Wait for app connector/API to be ready before running post_launch
            readiness_cmd = adapter.get_readiness_command() if adapter else None
            if readiness_cmd:
                for _retry in range(30):
                    out = vm.shell(readiness_cmd, wait=0.5)
                    if out.get("ok") and "available" in out.get("stdout", "").lower():
                        break
                    time.sleep(2)
                else:
                    logger.warning("[setup_verifier] app connector not ready after 60s, proceeding anyway")

            for cmd in post_launch:
                if cmd:
                    # Import commands may take longer than default timeout
                    old_timeout = getattr(vm, 'timeout', 30)
                    vm.timeout = max(old_timeout, 90)
                    out = vm.shell(cmd, wait=5.0)
                    vm.timeout = old_timeout
                    if not out.get("ok"):
                        logger.warning(f"[setup_verifier] post_launch cmd failed: {cmd} → {out.get('stderr', '')[:200]}")
                    time.sleep(5)

        result.setup_ok = True
    except Exception as exc:
        logger.error(f"[setup_verifier] VM setup failed: {exc}")
        result.setup_ok = False
        result.status = "fail"
        result.instruction_issues.append({
            "severity": "error",
            "aspect": "operation_path",
            "description": f"VM setup execution failed: {exc}",
            "suggestion": "Check seed file and light_setup_spec configuration",
        })
        return result

    # Take initial screenshot
    screenshot_bytes: bytes | None = None
    try:
        screenshot_bytes = vm.screenshot_bytes()
        if artifact_dir:
            ss_path = artifact_dir / f"setup_screenshot_step{screenshot_counter}.png"
            ss_path.write_bytes(screenshot_bytes)
            result.setup_screenshot = str(ss_path)
            screenshot_counter += 1
    except Exception as exc:
        logger.warning(f"[setup_verifier] screenshot failed: {exc}")

    # --- Stage B: agent review loop ---
    logger.info("[setup_verifier] Stage B: agent reviewing instruction feasibility")
    instruction = task_package.get("instruction", "")
    task_guidance = task_package.get("task_guidance", "")
    tool_chain = task_package.get("tool_chain", [])
    verifier_code = task_package.get("verifier_code", "")
    cli_tools = task_package.get("cli_tools", [])
    seed_metadata = {
        k: v for k, v in seed.metadata.items()
        if k in ("object_names", "mesh_object_names", "material_names", "collection_names",
                 "object_count", "mesh_object_count", "material_count")
    }

    # Extract blend file path for CLI inspection
    blend_file = ""
    setup_spec = task_package.get("light_setup_spec", {})
    launch_cmd = setup_spec.get("app_launch", {}).get("command", [])
    if isinstance(launch_cmd, list):
        for arg in launch_cmd:
            if isinstance(arg, str) and arg.endswith(".blend"):
                blend_file = arg
                break
    if not blend_file:
        blend_file = task_package.get("result_vm_path", "")

    bpy_reference = task_package.get("bpy_reference", "")
    bpy_reference_section = (
        f"## bpy API Quick Reference\n\n{bpy_reference}" if bpy_reference else ""
    )

    # Select prompt template: adapter-specific or fallback to hardcoded Blender prompt
    prompt_template = REVIEW_SYSTEM_PROMPT
    if adapter is not None and hasattr(adapter, "get_setup_review_prompt"):
        adapter_prompt = adapter.get_setup_review_prompt()
        if adapter_prompt:
            prompt_template = adapter_prompt

    # Use {seed_file} as the unified placeholder; fall back to {blend_file} for legacy prompt
    if "{seed_file}" in prompt_template:
        system_prompt = prompt_template.format(
            instruction=instruction,
            task_guidance=task_guidance,
            tool_chain=_format_tool_chain_for_review(tool_chain),
            seed_metadata=json.dumps(seed_metadata, ensure_ascii=False, indent=2),
            verifier_code=verifier_code[:2000],
            seed_file=blend_file,
            cli_tools=_format_cli_tools_for_review(cli_tools),
            bpy_reference_section=bpy_reference_section,
        )
    else:
        system_prompt = prompt_template.format(
            instruction=instruction,
            task_guidance=task_guidance,
            tool_chain=_format_tool_chain_for_review(tool_chain),
            seed_metadata=json.dumps(seed_metadata, ensure_ascii=False, indent=2),
            verifier_code=verifier_code[:2000],
            blend_file=blend_file,
            cli_tools=_format_cli_tools_for_review(cli_tools),
            bpy_reference_section=bpy_reference_section,
        )

    import base64
    messages: list[dict] = []
    # Add initial screenshot with system prompt as user message
    if screenshot_bytes:
        b64 = base64.b64encode(screenshot_bytes).decode("ascii")
        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": system_prompt + "\n\nHere is the current Blender screen after setup. Begin your review."},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            ],
        })
    else:
        messages.append({"role": "user", "content": system_prompt + "\n\nSetup is complete. Begin your review (no screenshot available)."})

    review_log: list[dict] = []
    verdict_data: dict[str, Any] | None = None

    def _take_screenshot() -> bytes | None:
        """Take screenshot, save artifact, return bytes."""
        nonlocal screenshot_counter
        try:
            ss = vm.screenshot_bytes()
            if artifact_dir:
                ss_path = artifact_dir / f"setup_screenshot_step{screenshot_counter}.png"
                ss_path.write_bytes(ss)
                screenshot_counter += 1
            return ss
        except Exception as exc:
            logger.warning(f"[setup_verifier] screenshot failed: {exc}")
            return None

    def _build_user_message(text: str, ss_bytes: bytes | None) -> dict:
        """Build user message with screenshot attached (like kimi_agent)."""
        if ss_bytes:
            b64 = base64.b64encode(ss_bytes).decode("ascii")
            return {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                    {"type": "text", "text": text},
                ],
            }
        return {"role": "user", "content": text}

    for step in range(max_steps):
        # On the last step, force the agent to decide
        remaining = max_steps - step
        if remaining == 1:
            messages.append(_build_user_message(
                f"[Step {step+1}/{max_steps}] THIS IS YOUR LAST ACTION. You MUST output ##Type: decide with your JSON verdict NOW.",
                _take_screenshot(),
            ))

        try:
            msg = call_llm_message(
                model_name, base_url or "", api_key,
                messages, max_tokens=16384, temperature=0.3,
            )
            raw = msg.get("content", "")
        except Exception as exc:
            logger.warning(f"[setup_verifier] LLM call failed at step {step}: {exc}")
            break

        action = _parse_agent_action(raw)
        review_log.append({"step": step, **action})
        messages.append({"role": "assistant", "content": raw})

        if action["type"] == "decide":
            verdict_data = _parse_verdict(raw)
            break
        elif remaining == 1:
            # Last step but agent didn't decide — try to parse verdict from response anyway
            verdict_data = _parse_verdict(raw)
            break
        elif action["type"] == "shell":
            try:
                shell_result = vm.shell(action["command"], wait=5)
                stdout = (shell_result.get("stdout", "") or "")[:2000]
                stderr = (shell_result.get("stderr", "") or "")[:500]
                feedback_text = f"Shell output:\n{stdout}\n{stderr}".strip()
            except Exception as exc:
                feedback_text = f"Shell command failed: {exc}"
            # Always attach fresh screenshot after action
            ss = _take_screenshot()
            step_hint = f"[Step {step+1}/{max_steps} done, {remaining-1} remaining] "
            if remaining == 2:
                step_hint += "⚠️ NEXT STEP IS YOUR LAST — you must decide next. "
            messages.append(_build_user_message(step_hint + feedback_text, ss))
        elif action["type"] == "gui":
            try:
                # Strip ```python ... ``` fencing if agent included it
                gui_code = action["command"]
                code_match = re.search(r"```(?:python)?\s*(.*?)\s*```", gui_code, re.DOTALL)
                if code_match:
                    gui_code = code_match.group(1).strip()
                vm.gui(gui_code)
                time.sleep(1)
                feedback_text = "GUI action executed."
            except Exception as exc:
                feedback_text = f"GUI action failed: {exc}"
            # Always attach fresh screenshot after action
            ss = _take_screenshot()
            step_hint = f"[Step {step+1}/{max_steps} done, {remaining-1} remaining] "
            if remaining == 2:
                step_hint += "⚠️ NEXT STEP IS YOUR LAST — you must decide next. "
            messages.append(_build_user_message(step_hint + feedback_text, ss))
        else:
            # Unknown action or legacy "screenshot" — just take screenshot and continue
            ss = _take_screenshot()
            step_hint = f"[Step {step+1}/{max_steps} done, {remaining-1} remaining] "
            messages.append(_build_user_message(step_hint + "Here is the current screenshot. Please continue your review.", ss))

    # Save review log
    if artifact_dir:
        log_path = artifact_dir / "setup_review_log.json"
        log_path.write_text(json.dumps(review_log, ensure_ascii=False, indent=2), encoding="utf-8")

    # Parse verdict
    if not verdict_data:
        # Agent may have embedded verdict in non-decide steps; check review_log
        for entry in reversed(review_log):
            if entry.get("verdict"):
                verdict_data = _parse_verdict(entry["verdict"])
                if verdict_data:
                    break

    if verdict_data:
        result.status = verdict_data.get("status", "needs_revision")
        result.instruction_issues = verdict_data.get("instruction_issues", [])
        result.revised_instruction = verdict_data.get("revised_instruction")
        result.revised_task_guidance = verdict_data.get("revised_task_guidance")
        result.revision_reason = verdict_data.get("revision_reason", "")
        if verdict_data.get("setup_ok") is not None:
            result.setup_ok = verdict_data["setup_ok"]
    else:
        logger.warning("[setup_verifier] Agent did not produce a verdict, marking needs_revision")
        result.status = "needs_revision"
        result.revision_reason = "Agent review inconclusive (no verdict produced)"

    # --- Stage C: Verifier dry-run ---
    result = _run_verifier_dryrun(result, task_package, vm, str(artifact_dir) if artifact_dir else None)

    # Save final review result
    if artifact_dir:
        result_path = artifact_dir / "review_result.json"
        result_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    return result


# ---------------------------------------------------------------------------
# Stage C: Verifier Dry-Run
# ---------------------------------------------------------------------------


def _run_verifier_dryrun(
    result: SetupReviewResult,
    task_package: dict[str, Any],
    vm,
    log_dir: str | None = None,
) -> SetupReviewResult:
    """Execute verifier on VM in baseline state (task not done → expect score=0)."""
    verifier_code = task_package.get("verifier_code", "")
    result_vm_path = task_package.get("result_vm_path", "")
    expected = task_package.get("expected") or {}

    if not verifier_code or not result_vm_path:
        result.verifier_executed = False
        return result

    # Build wrapper that calls verify() and prints the score
    # Adapters differ on verifier signature: blender uses verify(result, expected, **kwargs)
    # while zotero uses verify() with hardcoded paths. Handle both.
    wrapper = f"""{verifier_code}

if __name__ == "__main__":
    import sys, inspect
    try:
        sig = inspect.signature(verify)
        params = list(sig.parameters.keys())
        if params:
            score = verify(result="{result_vm_path}", expected={repr(expected)})
        else:
            _out = verify()
            # Zotero-style: returns dict with "success" bool
            if isinstance(_out, dict):
                score = 1.0 if _out.get("success") else 0.0
            elif isinstance(_out, (int, float)):
                score = float(_out)
            else:
                score = 0.0
        if isinstance(score, dict):
            score = 1.0 if score.get("success") else 0.0
        print(f"VERIFIER_SCORE={{score}}")
    except Exception as exc:
        print(f"VERIFIER_ERROR={{type(exc).__name__}}: {{exc}}", file=sys.stderr)
        sys.exit(1)
"""

    logger.info("[setup_verifier] Stage C: running verifier dry-run on VM")
    result.verifier_executed = True

    try:
        # Write verifier to VM
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
            f.write(wrapper)
            local_tmp = f.name

        vm.upload_file(local_tmp, "/tmp/_verifier_dryrun.py")
        Path(local_tmp).unlink(missing_ok=True)

        # Execute
        exec_result = vm.shell("python3 /tmp/_verifier_dryrun.py", wait=30)
        stdout = exec_result.get("stdout", "") or ""
        stderr = exec_result.get("stderr", "") or ""
        returncode = exec_result.get("returncode", -1)

        if log_dir:
            log_path = Path(log_dir) / "verifier_dryrun.json"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(json.dumps({
                "stdout": stdout[:3000],
                "stderr": stderr[:3000],
                "returncode": returncode,
            }, ensure_ascii=False, indent=2), encoding="utf-8")

        if returncode != 0 or "VERIFIER_ERROR" in stderr:
            # Auto-fix: replace wrong CLI binary names with correct format
            if "FileNotFoundError" in stderr and _try_fix_cli_commands(verifier_code) != verifier_code:
                fixed_code = _try_fix_cli_commands(verifier_code)
                logger.info("[setup_verifier] Stage C: auto-fixing CLI commands in verifier, retrying")
                fixed_wrapper = f"""{fixed_code}

if __name__ == "__main__":
    import sys, inspect
    try:
        sig = inspect.signature(verify)
        params = list(sig.parameters.keys())
        if params:
            score = verify(result="{result_vm_path}", expected={repr(expected)})
        else:
            _out = verify()
            if isinstance(_out, dict):
                score = 1.0 if _out.get("success") else 0.0
            elif isinstance(_out, (int, float)):
                score = float(_out)
            else:
                score = 0.0
        if isinstance(score, dict):
            score = 1.0 if score.get("success") else 0.0
        print(f"VERIFIER_SCORE={{score}}")
    except Exception as exc:
        print(f"VERIFIER_ERROR={{type(exc).__name__}}: {{exc}}", file=sys.stderr)
        sys.exit(1)
"""
                with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
                    f.write(fixed_wrapper)
                    local_tmp2 = f.name
                vm.upload_file(local_tmp2, "/tmp/_verifier_dryrun.py")
                Path(local_tmp2).unlink(missing_ok=True)
                exec_result = vm.shell("python3 /tmp/_verifier_dryrun.py", wait=30)
                stdout = exec_result.get("stdout", "") or ""
                stderr = exec_result.get("stderr", "") or ""
                returncode = exec_result.get("returncode", -1)

                # Update task_package with fixed verifier
                task_package["verifier_code"] = fixed_code

            if returncode != 0 or "VERIFIER_ERROR" in stderr:
                result.verifier_runs = False
                result.verifier_error = stderr[:500] or f"exit code {returncode}"
                # Escalate to fail if verifier can't even run
                if result.status == "pass":
                    result.status = "needs_revision"
                result.instruction_issues.append({
                    "severity": "error",
                    "aspect": "verifier_logic",
                    "description": f"Verifier crashes on dry-run: {result.verifier_error[:200]}",
                    "suggestion": "Fix verifier_code to handle the case where the task hasn't been completed yet",
                })
            else:
                result.verifier_runs = True
                score_match = re.search(r"VERIFIER_SCORE=([\d.]+)", stdout)
                if score_match:
                    result.verifier_baseline_score = float(score_match.group(1))
                    if result.verifier_baseline_score > 0.3:
                        result.instruction_issues.append({
                            "severity": "warning",
                            "aspect": "verifier_logic",
                            "description": f"Verifier returns {result.verifier_baseline_score} before task is done (expected 0.0)",
                            "suggestion": "Verifier may be too lenient — tighten the success criteria",
                        })
                else:
                    result.verifier_baseline_score = -1.0
                    result.verifier_error = "Could not parse score from verifier output"
        else:
            result.verifier_runs = True
            # Parse score
            score_match = re.search(r"VERIFIER_SCORE=([\d.]+)", stdout)
            if score_match:
                result.verifier_baseline_score = float(score_match.group(1))
                if result.verifier_baseline_score > 0.3:
                    result.instruction_issues.append({
                        "severity": "warning",
                        "aspect": "verifier_logic",
                        "description": f"Verifier returns {result.verifier_baseline_score} before task is done (expected 0.0)",
                        "suggestion": "Verifier may be too lenient — tighten the success criteria",
                    })
            else:
                result.verifier_baseline_score = -1.0
                result.verifier_error = "Could not parse score from verifier output"

    except Exception as exc:
        result.verifier_runs = False
        result.verifier_error = f"{type(exc).__name__}: {exc}"
        logger.warning(f"[setup_verifier] verifier dry-run failed: {exc}")

    return result
