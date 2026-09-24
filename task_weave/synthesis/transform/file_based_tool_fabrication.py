"""Seed-aware wrapper around the standard tool fabrication step."""

from __future__ import annotations

from task_weave.synthesis.steps.tool_fabrication import ToolFabricationStep
from task_weave.synthesis.seed_manifest import SeedRecord


class FileBasedToolFabricationStep(ToolFabricationStep):
    """Inject seed context into the standard GUI tool fabrication prompt."""

    name = "file_based_tool_fabrication"

    def build_messages(self, ctx: dict) -> list[dict]:
        seed: SeedRecord | None = ctx.get("seed_record")
        if seed is not None:
            seed_desc = (
                f"Seed file context:\n"
                f"- seed_id: {seed.seed_id}\n"
                f"- local_path: {seed.local_path}\n"
                f"- format: {seed.format}\n"
                f"- file_size: {seed.file_size}\n"
            )
            semantic_summary = ctx.get("seed_semantic_summary") or {}
            if semantic_summary:
                seed_desc += (
                    f"- likely_asset_type: {semantic_summary.get('likely_asset_type', '')}\n"
                    f"- one_sentence_caption: {semantic_summary.get('one_sentence_caption', '')}\n"
                    f"- plausible_user_labels: {semantic_summary.get('plausible_user_labels', [])}\n"
                )
            app_description = ctx.get("app_description", "Blender")
            ctx = dict(ctx)
            ctx["app_description"] = (
                f"{app_description}\n\n"
                "Task context constraint: the seed scene is already loaded when the task begins. "
                "Do not propose tools whose main purpose is opening, importing, or browsing for a file. "
                "Prefer tools that operate on the already-open scene.\n\n"
                f"{seed_desc}"
            )
        return super().build_messages(ctx)
