"""ToolFabricationStep — analyse desktop GUI screenshots and design one custom tool."""

import json
import re

from loguru import logger
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from task_weave.synthesis.pipeline import SynthStep


PROMPT = """
You are an expert API designer for desktop application automation.

Given one or more GUI screenshots and an app description, your job is to design ONE custom tool that would be most useful for automating meaningful tasks in this desktop application.

Key concept: a tool here is a high-level abstraction that encapsulates a sequence of desktop GUI interactions — such as mouse clicks, double-clicks, right-clicks, drag-and-drop, keyboard shortcuts, menu navigation, and text input — into a single callable operation. The tool does NOT require access to any backend API; it is implemented purely by orchestrating GUI actions on the screen.

The tool must:
1. Be specific to this application's domain and workflows — not a generic mouse/keyboard utility.
2. Represent a meaningful, reusable user action that is non-trivial to perform in a single step (i.e., it requires multiple GUI interactions to complete).
3. Have a clear use case that helps an agent complete realistic user goals.
4. Be implementable purely through desktop GUI operations: click, double-click, right-click, drag, keyboard shortcut, menu traversal, text input, etc.

Inputs:

[GUI Screenshot(s)]
(see attached screenshot(s))

[Application Description]
APP_DESCRIPTION

Output format — return exactly this structure:

Rationale:
<2–4 sentences explaining what workflow this tool encapsulates, which GUI actions it combines, and why abstracting it as a single tool is valuable>

Tool Spec:
```json
{
  "name": "<tool_name_in_snake_case>",
  "description": "<one sentence describing what the tool does and which GUI interactions it performs>"
}
```

Additional requirements:
- The tool name must be specific and descriptive (e.g. `create_labeled_layer`, not `do_action`).
- The tool name must express a reusable GUI operation capability, not seed-specific content, business domain, or diagram topic.
- If a proposed name includes a specific diagram role like `decision`, `network`, `uml`, `login_screen`, or other subject-matter nouns, generalize it to the underlying GUI capability instead.
- The description must mention the concrete GUI steps involved (e.g. "opens the Layers panel, double-clicks the target layer, types the new name, and presses Enter to confirm").
- The description should explain GUI steps in general operational terms and avoid hard-coding a particular seed's content, workflow story, or business scenario unless that wording is visible as a stable app-native concept in the UI itself.
- Do not include input parameters or schema — only name and description.
- Do not output anything outside the required format.
"""

PROMPT_WITH_REASONING = """
You are an expert API designer for desktop application automation.

Given one or more GUI screenshots, an app description, and the exploration agent's reasoning about each screenshot, your job is to design ONE custom tool that would be most useful for automating meaningful tasks in this desktop application.

Key concept: a tool here is a high-level abstraction that encapsulates a sequence of desktop GUI interactions — such as mouse clicks, double-clicks, right-clicks, drag-and-drop, keyboard shortcuts, menu navigation, and text input — into a single callable operation. The tool does NOT require access to any backend API; it is implemented purely by orchestrating GUI actions on the screen.

The tool must:
1. Be specific to this application's domain and workflows — not a generic mouse/keyboard utility.
2. Represent a meaningful, reusable user action that is non-trivial to perform in a single step (i.e., it requires multiple GUI interactions to complete).
3. Have a clear use case that helps an agent complete realistic user goals.
4. Be implementable purely through desktop GUI operations: click, double-click, right-click, drag, keyboard shortcut, menu traversal, text input, etc.

Inputs:

[Exploration Agent Reasoning]
The following is the exploration agent's thinking about what UI elements it observed and why it chose each action. Use this to better understand what was discovered in each screenshot.

EXPLORATION_REASONING

[GUI Screenshot(s)]
(see attached screenshot(s))

[Application Description]
APP_DESCRIPTION

Output format — return exactly this structure:

Rationale:
<2–4 sentences explaining what workflow this tool encapsulates, which GUI actions it combines, and why abstracting it as a single tool is valuable>

Tool Spec:
```json
{
  "name": "<tool_name_in_snake_case>",
  "description": "<one sentence describing what the tool does and which GUI interactions it performs>"
}
```

Additional requirements:
- The tool name must be specific and descriptive (e.g. `create_labeled_layer`, not `do_action`).
- The tool name must express a reusable GUI operation capability, not seed-specific content, business domain, or diagram topic.
- If a proposed name includes a specific diagram role like `decision`, `network`, `uml`, `login_screen`, or other subject-matter nouns, generalize it to the underlying GUI capability instead.
- Prefer names like `add_styled_shape`, `duplicate_and_rename_shape`, `create_labeled_branch`, or `apply_shape_color_theme` over names that mention a specific seed's diagram subject.
- The description must mention the concrete GUI steps involved (e.g. "opens the Layers panel, double-clicks the target layer, types the new name, and presses Enter to confirm").
- The description should explain GUI steps in general operational terms and avoid hard-coding a particular seed's content, workflow story, or business scenario unless that wording is visible as a stable app-native concept in the UI itself.
- Do not include input parameters or schema — only name and description.
- Do not output anything outside the required format.
"""


class ToolFabricationStep(SynthStep):
    """Analyse one or more desktop app screenshots and design one custom GUI-based tool."""

    name = "tool_fabrication"

    def build_messages(self, ctx: dict) -> list[dict]:
        app_description = ctx.get("app_description") or "(not provided)"
        urls: list[str] = ctx.get("image_data_urls") or []
        if not urls and ctx.get("image_data_url"):
            urls = [ctx["image_data_url"]]

        reasoning: list[str] = [r for r in ctx.get("window_reasoning", []) if r]
        if reasoning:
            reasoning_text = "\n\n".join(
                f"Screenshot {i + 1} reasoning: {r}" for i, r in enumerate(reasoning)
            )
            prompt = PROMPT_WITH_REASONING.replace(
                "EXPLORATION_REASONING", reasoning_text
            ).replace("APP_DESCRIPTION", app_description)
        else:
            prompt = PROMPT.replace("APP_DESCRIPTION", app_description)

        content: list[dict] = [{"type": "text", "text": prompt}]
        for url in urls:
            content.append({"type": "image_url", "image_url": {"url": url}})

        return [{"role": "user", "content": content}]

    def parse_response(self, raw: str, ctx: dict) -> dict:
        rationale = ""
        spec: dict = {}

        rationale_match = re.search(
            r"Rationale\s*:\s*(.*?)(?=Tool\s+Spec\s*:|```|$)",
            raw, re.IGNORECASE | re.DOTALL,
        )
        if rationale_match:
            rationale = rationale_match.group(1).strip()

        json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
        if json_match:
            try:
                spec = json.loads(json_match.group(1))
            except json.JSONDecodeError as e:
                logger.warning(f"[{self.name}] failed to parse tool spec JSON: {e}")

        if not rationale:
            rationale = raw.strip()

        return {
            "fabricated_tool_rationale": rationale,
            "fabricated_tool_spec": spec,
        }

    def display(self, result: dict, console: Console) -> None:
        text = Text()
        text.append("Rationale\n\n", style="bold green")
        text.append(result.get("fabricated_tool_rationale", "") + "\n\n", style="white")
        spec = result.get("fabricated_tool_spec", {})
        if spec:
            text.append("Tool Spec\n\n", style="bold yellow")
            text.append(json.dumps(spec, indent=2, ensure_ascii=False), style="cyan")
        console.print(Panel(text, title="[bold blue]Tool Fabrication", border_style="blue", padding=(1, 2)))
