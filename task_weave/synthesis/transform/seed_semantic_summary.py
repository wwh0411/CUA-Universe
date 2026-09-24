"""Semantic summarization for a file-based seed."""

from __future__ import annotations

import json
import re

from loguru import logger
from rich.console import Console
from rich.panel import Panel

from task_weave.synthesis.pipeline import SynthStep
from task_weave.synthesis.seed_manifest import SeedRecord


PROMPT = """\
You are summarizing a file-based desktop seed for downstream task synthesis.

You are given:
- file metadata and descriptive fields parsed from the seed manifest
- screenshots of the file after being opened in its desktop application

Your job is to infer the highest-value semantic signals that are missing from the raw metadata so later stages understand what this file is actually about.

Seed information:
SEED_INFO

Return ONLY one JSON block in this shape:
```json
{
  "likely_asset_type": "chair / dining table / lamp / unknown",
  "confidence": 0.0,
  "one_sentence_caption": "short description of what this asset appears to be",
  "plausible_user_labels": ["chair", "furniture", "wooden chair"],
  "semantic_observations": [
    "what visual cues support the guess",
    "what is still uncertain"
  ],
  "task_affordances": [
    "rename main object",
    "change material color"
  ]
}
```

Rules:
1. Use filename, description, visible labels, and screenshots together; do not rely on only one source.
2. Do not default to `unknown` if the file's topic, diagram type, or domain is reasonably clear from the filename, description, or visible labels.
3. Prefer identifying the file's semantic role and subject matter, such as architecture diagram, taxonomy tree, decision flowchart, neural-network pipeline, org chart, or UML-like model.
4. In `task_affordances`, include 3-6 concrete edit goals that fit this file's semantics, such as restyling, relabeling, extending a diagram branch, adding a page, exporting, or reorganizing layout.
5. Do not hallucinate fine-grained details that are not visible.
6. Confidence must be between 0.0 and 1.0.
"""


def _parse_json_block(raw: str) -> dict:
    blocks = re.findall(r"```(?:json)?\s*(.*?)\s*```", raw, re.DOTALL)
    text = blocks[0] if blocks else raw.strip()
    return json.loads(text)


class SeedSemanticSummaryStep(SynthStep):
    name = "seed_semantic_summary"

    def build_prompt_text(self, ctx: dict) -> str:
        seed: SeedRecord | None = ctx.get("seed_record")
        if seed is None:
            raise ValueError("ctx['seed_record'] is required")
        return PROMPT.replace("SEED_INFO", seed.to_prompt_block())

    def build_debug_payload(self, ctx: dict, screenshot_paths: list[str] | None = None) -> dict:
        seed: SeedRecord | None = ctx.get("seed_record")
        if seed is None:
            raise ValueError("ctx['seed_record'] is required")
        return {
            "seed_id": seed.seed_id,
            "seed_prompt_block": seed.to_prompt_block(),
            "prompt_text": self.build_prompt_text(ctx),
            "screenshot_count": len(ctx.get("image_data_urls", [])),
            "screenshot_paths": list(screenshot_paths or []),
        }

    def build_messages(self, ctx: dict) -> list[dict]:
        prompt = self.build_prompt_text(ctx)
        content: list[dict] = [{"type": "text", "text": prompt}]
        for url in ctx.get("image_data_urls", []):
            content.append({"type": "image_url", "image_url": {"url": url}})
        return [{"role": "user", "content": content}]

    def parse_response(self, raw: str, ctx: dict) -> dict:
        try:
            summary = _parse_json_block(raw)
        except Exception as exc:
            logger.warning(f"[{self.name}] failed to parse semantic summary JSON: {exc}")
            return {
                "seed_semantic_summary": {},
                "seed_semantic_summary_errors": [f"json_parse_error: {exc}"],
            }

        errors: list[str] = []
        asset_type = summary.get("likely_asset_type")
        if not isinstance(asset_type, str) or not asset_type.strip():
            errors.append("likely_asset_type must be a non-empty string")
        confidence = summary.get("confidence")
        if not isinstance(confidence, (int, float)) or not (0.0 <= float(confidence) <= 1.0):
            errors.append("confidence must be a number between 0.0 and 1.0")
        for key in ("one_sentence_caption",):
            value = summary.get(key)
            if not isinstance(value, str) or not value.strip():
                errors.append(f"{key} must be a non-empty string")
        for key in ("plausible_user_labels", "semantic_observations", "task_affordances"):
            value = summary.get(key)
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                errors.append(f"{key} must be a list[str]")
        return {
            "seed_semantic_summary": summary,
            "seed_semantic_summary_errors": errors,
        }

    def display(self, result: dict, console: Console) -> None:
        summary = result.get("seed_semantic_summary", {})
        errors = result.get("seed_semantic_summary_errors", [])
        lines = [
            f"likely_asset_type : {summary.get('likely_asset_type', '')}",
            f"confidence        : {summary.get('confidence', '')}",
            f"caption           : {summary.get('one_sentence_caption', '')}",
            f"errors            : {len(errors)}",
        ]
        if errors:
            lines.append("")
            lines.extend(f"- {err}" for err in errors[:8])
        console.print(
            Panel("\n".join(lines), title="[bold]seed_semantic_summary[/bold]", border_style="cyan")
        )
