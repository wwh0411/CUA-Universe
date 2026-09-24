"""Abstract base class for application adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.seed_manifest import SeedRecord


class AppAdapter(ABC):
    """Each supported application implements this interface.

    The pipeline delegates all app-specific behavior through these methods,
    keeping the orchestration logic generic.
    """

    name: str
    supported_formats: list[str]

    # ------------------------------------------------------------------
    # 1. Introspection (local, no VM needed)
    # ------------------------------------------------------------------

    @abstractmethod
    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        """Parse a seed file locally and return structured metadata."""

    # ------------------------------------------------------------------
    # 2. VM Preparation
    # ------------------------------------------------------------------

    @abstractmethod
    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        """Return canonical VM paths for the seed (source_vm_path, launch_vm_path, etc.)."""

    @abstractmethod
    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        """Upload seed to VM and do any format conversion. Return path dict."""

    @abstractmethod
    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        """Shell command to launch the app with the seed file on the VM."""

    @abstractmethod
    def build_kill_cmd(self) -> str:
        """Shell command to kill the app process."""

    # ------------------------------------------------------------------
    # 3. Exploration
    # ------------------------------------------------------------------

    @abstractmethod
    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        """Focus hint string for the explore agent."""

    @abstractmethod
    def get_app_description(self) -> str:
        """One-paragraph description of the app's capabilities (for LLM context)."""

    def get_app_launch_wait(self) -> float:
        """Seconds to wait after launching the app before taking screenshots."""
        return 10.0

    def get_readiness_command(self) -> str | None:
        """Shell command to check if the app's API/connector is ready.

        Should return exit code 0 and contain 'available' in stdout when ready.
        Return None if no readiness check is needed (app is ready after launch wait).
        """
        return None

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        """Return exploration goal specs for this app.

        Each entry is either a string key (resolved via GOAL_REGISTRY) or a dict
        with 'name' and 'prompt' keys. Override in subclasses to provide
        app-specific exploration goals.
        """
        from task_weave.synthesis.explore.goals import DEFAULT_GOAL_ORDER
        return list(DEFAULT_GOAL_ORDER)

    # ------------------------------------------------------------------
    # 3b. CLI Tools (optional)
    # ------------------------------------------------------------------

    def get_cli_registry(self) -> list[dict[str, Any]]:
        """Return CLI tool definitions for this app. Default: empty (no CLI tools)."""
        return []

    def get_gui_whitelist(self) -> list[dict[str, Any]]:
        """Return GUI tools that should survive CLI-heavy dedup. Default: none."""
        return []

    def get_cli_gui_sync_hint(self) -> str:
        """Return app-specific instructions for syncing CLI changes to GUI.

        This text is injected into the agent's system prompt CLI section.
        Should explain exactly how to reload/verify CLI changes in the GUI
        for this specific application.

        Return empty string if CLI changes auto-sync to GUI (no action needed).
        """
        return ""

    def canonicalize_tool_name(self, name: str) -> str:
        """Map legacy or alias names to an app-owned canonical name."""
        return name

    def normalize_tool_candidate(self, tool: dict[str, Any]) -> dict[str, Any]:
        """Normalize a raw tool candidate without changing fixed CLI API names."""
        normalized = dict(tool)
        name = str(tool.get("name", "") or "")
        canonical = self.canonicalize_tool_name(name)
        normalized["name"] = canonical
        if canonical != name:
            aliases = list(tool.get("aliases", []) or [])
            if name not in aliases:
                aliases.append(name)
            normalized["aliases"] = aliases
            normalized["canonicalized_from"] = name
        return normalized

    def finalize_tool_pool(self, tool_pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """App-specific final policy pass over the global tool pool."""
        return tool_pool

    def is_tool_chain_compatible_with_seed(self, seed: SeedRecord, chain: dict[str, Any]) -> bool:
        """Return whether a candidate chain is suitable for this specific seed.

        The default keeps existing app behavior unchanged. App adapters can use
        this to prevent seed/type mismatches before task synthesis.
        """
        return True

    # ------------------------------------------------------------------
    # 4. Task Synthesis
    # ------------------------------------------------------------------

    @abstractmethod
    def get_synthesis_prompt(self) -> str:
        """Full prompt template for TaskPackageSynthesisStep."""

    @abstractmethod
    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        """Map tool names to semantic keyword tuples for coverage validation."""

    def enrich_task_guidance(self, guidance: dict[str, Any], seed: SeedRecord) -> dict[str, Any]:
        """Optionally add app-specific UI hints to task guidance. Default: no-op."""
        return guidance

    def postprocess_task_package(
        self,
        pkg: dict[str, Any],
        seed: SeedRecord,
        tool_chain: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """App-specific final pass after canonical task package construction."""
        return pkg

    # ------------------------------------------------------------------
    # 5. Validation
    # ------------------------------------------------------------------

    def get_procedural_tokens(self) -> tuple[str, ...]:
        """Tokens that indicate a procedural (step-by-step) instruction."""
        return ("step 1", "step 2", "first,", "then,", "next,", "finally,")

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        """Tokens indicating reliance on transient UI state."""
        return ()

    def validate_export_task(self, pkg: dict[str, Any]) -> list[str]:
        """App-specific export task validation. Return list of error strings."""
        return []

    def get_default_export_extension(self, tool_chain: list[dict[str, Any]] | None = None) -> str:
        """Return this app's fallback extension for synthesized export artifacts."""
        return ""

    def get_allowed_export_suffixes(self) -> tuple[str, ...] | None:
        """Return allowed result/export suffixes for this app, or None for no restriction."""
        return None

    # ------------------------------------------------------------------
    # 5b. Setup review prompt
    # ------------------------------------------------------------------

    def get_setup_review_prompt(self) -> str:
        """Return the system prompt template for setup verification review.

        Subclasses should override with app-specific prompts.
        The template may use these format placeholders:
        {instruction}, {task_guidance}, {tool_chain}, {seed_metadata},
        {verifier_code}, {seed_file}, {cli_tools}, {bpy_reference_section}
        """
        return """\
You are a quality reviewer for desktop automation benchmark tasks.

You are looking at an application window that has just been set up with a seed file.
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

Seed file path: {seed_file}

Available CLI Tools (formal task interface):
{cli_tools}

{bpy_reference_section}

Check these aspects:
1. TARGET VISIBILITY: Are objects/elements mentioned in the instruction
   actually visible or reachable in the current application state?
2. OPERATION FEASIBILITY: Can the described operations be performed from
   the current application state?
3. NAMING ACCURACY: Do the names in the instruction match what's actually shown in the UI?
4. SPECIFICITY: Is the instruction specific enough for an agent to execute unambiguously?
5. VERIFIER LOGIC: Does the verifier check properties consistent with what the instruction asks?
6. CLI FEASIBILITY: If the task guidance contains CLI tool commands, check whether the
   referenced names, parameters, and output paths are correct for this seed and whether
   the command matches an available CLI tool usage pattern.

A screenshot of the current application state is provided with each message.
You have up to 8 actions. Available action types:
- shell: Run a shell command for inspection (read-only commands like ls, cat, wmctrl -l).
- gui: Perform a GUI action to explore (e.g., click to expand, switch view)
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

    # ------------------------------------------------------------------
    # 6. Setup spec helpers
    # ------------------------------------------------------------------

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        """Build a light_setup_spec dict for task package generation."""
        paths = self.get_vm_paths(seed)
        source_name = Path(paths["source_vm_path"]).name
        launch_name = Path(paths["launch_vm_path"]).name
        spec: dict[str, Any] = {
            "files_to_place": [
                {
                    "resource_path": f"resources/{Path(seed.local_path).name}",
                    "path": paths["source_vm_path"],
                }
            ],
            "app_launch": {
                "command": self._default_app_launch_command(paths),
                "window_title": launch_name,
            },
        }
        # Inject CLI tool definitions from adapter registry (app-specific)
        cli_registry = self.get_cli_registry()
        if cli_registry:
            spec["cli_tools"] = [
                {
                    "name": t["name"],
                    "description": t["description"],
                    "usage": t.get("usage", ""),
                    "params": dict(t.get("params", {})),
                }
                for t in cli_registry
            ]
        return spec

    def _default_app_launch_command(self, paths: dict[str, str]) -> list[str]:
        """Override in subclass if needed."""
        return [self.name, paths["launch_vm_path"]]

    def build_seed_resource_spec(self, seed: SeedRecord) -> dict[str, str]:
        """Build resource spec for task package."""
        paths = self.get_vm_paths(seed)
        return {
            "local_path": f"resources/{Path(seed.local_path).name}",
            "vm_path": paths["source_vm_path"],
            "launch_vm_path": paths["launch_vm_path"],
            "format": seed.format,
        }
