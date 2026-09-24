"""Adapter for GIMP raster image editing seeds."""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any

from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.seed_manifest import SeedRecord


GIMP_SYNTHESIS_PROMPT = """\
You synthesize OSWorld file-based tasks for GIMP image editing.

You are given:
- a specific PNG or JPEG seed image that will exist before the task starts
- screenshots/support context from exploring GIMP on related seeds
- a tool chain that the task should naturally require

The seed is a PNG or JPEG image already opened in the GIMP GUI. A companion
CLI project file is also prepared at `/home/user/Documents/<seed_stem>.gimp-cli.json`.
The CLI project starts with one background layer that points to the seed image.
Use the current seed metadata block to derive `<seed_stem>` from `seed_filename`
by removing the extension. If the current `seed_filename` is `<name>.<ext>`, the
prepared project is `/home/user/Documents/<name>.gimp-cli.json` and the required
export path is `/home/user/Documents/<name>_result.png`.
When the metadata block includes `prepared_cli_project_path`,
`required_result_vm_path`, or `forbidden_output_paths`, those fields are
authoritative.

Generate one high-quality task package as JSON. The task must be a concrete
image-editing request that can be judged from an exported raster result.

Seed information:
SEED_INFO

Semantic summary:
SEED_SEMANTIC_SUMMARY

Application:
APP_DESCRIPTION

Tool chain:
TOOL_CHAIN

Exploration reasoning:
EXPLORATION_REASONING

Supporting exploration runs:
SUPPORT_RUNS

## Available CLI Tools

CLI_TOOL_REGISTRY

Hard requirements:
1. The instruction must ask for a final exported image, not just an in-GUI state.
2. Set `related_apps` to ["gimp"].
3. Set `result_vm_path` to an exported image under `/home/user/Documents/`.
   It MUST be `/home/user/Documents/<seed_stem>_result.png` for the CURRENT seed.
   Never use `/home/user/Documents/seed_result.png` and never reuse any output
   path from a different seed.
4. `task_guidance` must mention the exact prepared CLI project path and the exact
   export path for the CURRENT seed. Prefer the exact `prepared_cli_project_path`
   and `required_result_vm_path` from the seed metadata block. Use
   `cli-anything-gimp --json --project "<prepared_cli_project_path>" ...`.
   Do NOT create a new blank project and do NOT use `seed.gimp-cli.json`; the
   prepared sidecar project already exists.
   Do NOT write registry labels such as `gimp_canvas_info`, `gimp_draw_rect`,
   or `gimp_export_render` as executable commands. If mentioning a CLI action,
   always write the full executable command, for example
   `cli-anything-gimp --json --project "/home/user/Documents/<seed_stem>.gimp-cli.json" canvas info`.
5. The final result-producing action should be `export render <result_path>
   --format png --overwrite`.
6. The verifier must inspect only the `result` argument and optional values from
   `expected`. Do not hardcode a different `/home/user/Documents/...` path.
7. The verifier should use Pillow when possible. It may check dimensions, mode,
   dominant colors, changed mean brightness/contrast, presence of drawn text/box
   by sampling regions, crop/resize geometry, or histogram changes.
8. Do not write procedural instructions like "Step 1, Step 2". Write a natural
   end-state instruction.
9. Avoid vague goals such as "make it better" or subjective aesthetics with no
   measurable verifier.
10. Do not require OCR or exact human recognition unless the verifier can check
    the same property robustly.
11. The instruction must match the CURRENT seed content. Do not mention a moon,
    poster, badge, product label, sale sticker, or any other object unless that
    object is present in the current seed metadata/caption/task hints.
12. If the current seed metadata contains `avoid_mentions`, treat every listed
    phrase as forbidden for this task's instruction, guidance, rationale,
    verifier comments, and expected fields.
13. Do not ask for clean object removal, content-aware fill, healing, clone
    stamp, seamless background cleanup, or "remove sticker/object/text" edits.
    The available GIMP CLI can draw overlays, blur/redact regions, recolor,
    crop/resize, add text/rectangles, and apply filters; it cannot reconstruct
    hidden background naturally. If a seed contains a sticker, icon, badge,
    arrow, scratch, stamp box, portrait, or other object, prefer recoloring it,
    outlining/highlighting it, blurring/redacting it, adding a label near it, or
    covering it with an explicitly visible redaction/highlight box. Do not
    present a crude painted rectangle as a clean removal.
14. When seed metadata provides `stable_edit_regions`, prefer those named
    coordinates over approximate visual guessing. Generate rectangular overlay,
    rectangular outline, crop, and callout tasks that can be implemented with
    `draw rect`, `draw text`, `canvas crop`, filters, and `export render`.
15. For flat raster text already baked into the image, avoid tasks that ask to
    "change", "replace", or "update" old text unless the task explicitly asks
    for a visible patch or banner that covers the old text first. Adding a new
    visible label/banner in an empty region is preferred.
16. For circular stickers, icons, moons, or badges baked into a JPEG/PNG, avoid
    region recoloring that requires masks or shape selection. Prefer a visible
    rectangular outline, callout, blur/redaction box, crop, or full-image filter.

Good task families:
- brighten/darken or recolor a region, then export
- add a visible text label or warning box at a specific image area
- crop or resize to a named output dimension
- blur/redact a specified rectangular region
- add a border, badge, highlight rectangle, or callout
- convert to grayscale/sepia/invert, adjust contrast/saturation, sharpen/blur
- layer a small image or duplicate/crop part of the seed

Return JSON only. Required shape:
{
  "instruction": "Natural end-state task, including the export filename.",
  "task_guidance": "Concise implementation hint with exact CLI project/export paths.",
  "why_this_task_fits_this_seed": "...",
  "tool_chain": [
    {"name": "gimp_canvas_info", "mode": "cli", "purpose": "..."},
    {"name": "gimp_filter_add", "mode": "cli", "purpose": "..."},
    {"name": "gimp_export_render", "mode": "cli", "purpose": "..."}
  ],
  "cli_tools": [],
  "verifier_code": "import os\\n\\ndef verify(result, expected, **kwargs):\\n    if not result or not os.path.exists(result):\\n        return 0.0\\n    return 0.0",
  "expected": {"type": "rule", "rules": {}},
  "result_vm_path": "/home/user/Documents/<seed_stem>_result.png",
  "related_apps": ["gimp"]
}
"""


GIMP_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "gimp_project_new": ("new", "create", "blank", "project"),
    "gimp_project_open": ("open", "load", "project"),
    "gimp_project_save": ("save", "persist"),
    "gimp_project_info": ("info", "inspect", "summary"),
    "gimp_project_json": ("json", "inspect", "raw"),
    "gimp_project_profiles": ("profile", "preset"),
    "gimp_canvas_resize": ("resize", "canvas", "extend"),
    "gimp_canvas_scale": ("scale", "resize", "dimensions"),
    "gimp_canvas_crop": ("crop", "trim"),
    "gimp_canvas_mode": ("mode", "rgb", "grayscale", "convert"),
    "gimp_canvas_dpi": ("dpi", "resolution"),
    "gimp_canvas_info": ("canvas", "info", "dimensions"),
    "gimp_layer_new": ("layer", "new", "add"),
    "gimp_layer_add_from_file": ("layer", "import", "file", "add"),
    "gimp_layer_list": ("layer", "list", "inspect"),
    "gimp_layer_remove": ("layer", "remove", "delete"),
    "gimp_layer_duplicate": ("layer", "duplicate", "copy"),
    "gimp_layer_move": ("layer", "move", "order"),
    "gimp_layer_set": ("layer", "opacity", "visible", "blend", "offset"),
    "gimp_layer_flatten": ("flatten", "merge"),
    "gimp_layer_merge_down": ("merge", "down"),
    "gimp_filter_add": ("filter", "adjust", "blur", "brightness", "contrast"),
    "gimp_filter_list": ("filter", "list", "inspect"),
    "gimp_filter_list_available": ("filter", "available"),
    "gimp_filter_info": ("filter", "info"),
    "gimp_filter_set": ("filter", "set", "parameter"),
    "gimp_filter_remove": ("filter", "remove"),
    "gimp_draw_text": ("text", "label", "caption", "draw"),
    "gimp_draw_rect": ("rectangle", "box", "highlight", "draw"),
    "gimp_export_render": ("export", "render", "save", "png", "jpeg"),
    "gimp_export_presets": ("export", "preset"),
    "gimp_export_preset_info": ("export", "preset", "info"),
    "gimp_media_probe": ("probe", "image", "metadata"),
    "gimp_media_histogram": ("histogram", "colors", "brightness"),
    "gimp_media_list": ("media", "list"),
    "gimp_media_check": ("media", "check"),
    "gimp_session_undo": ("undo",),
    "gimp_session_redo": ("redo",),
    "gimp_session_history": ("history",),
    "gimp_session_status": ("status",),
}


def _image_meta(path: str) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    try:
        from PIL import Image

        with Image.open(path) as img:
            meta.update(
                {
                    "filename": Path(path).name,
                    "format": (img.format or "").lower(),
                    "width": int(img.width),
                    "height": int(img.height),
                    "mode": img.mode,
                }
            )
    except Exception:
        meta["filename"] = Path(path).name
    return meta


def _project_doc(seed: SeedRecord, paths: dict[str, str]) -> dict[str, Any]:
    width = int(seed.metadata.get("width") or 0)
    height = int(seed.metadata.get("height") or 0)
    mode = str(seed.metadata.get("mode") or "RGB")
    if width <= 0 or height <= 0:
        local_meta = _image_meta(seed.local_path)
        width = int(local_meta.get("width") or 1200)
        height = int(local_meta.get("height") or 900)
        mode = str(local_meta.get("mode") or mode or "RGB")
    if mode not in {"RGB", "RGBA", "L", "LA"}:
        mode = "RGB"
    return {
        "version": "1.0",
        "name": Path(seed.local_path).stem,
        "canvas": {
            "width": width,
            "height": height,
            "color_mode": mode,
            "background": "#ffffff",
            "dpi": 300,
        },
        "layers": [
            {
                "id": 0,
                "name": "Seed image",
                "type": "image",
                "source": paths["source_vm_path"],
                "visible": True,
                "opacity": 1.0,
                "blend_mode": "normal",
                "offset_x": 0,
                "offset_y": 0,
                "filters": [],
            }
        ],
        "selection": None,
        "guides": [],
        "metadata": {
            "seed_id": seed.seed_id,
            "source_vm_path": paths["source_vm_path"],
        },
        "history": [],
    }


@register_adapter
class GimpAdapter(AppAdapter):
    """Adapter for GIMP seeds backed by PNG/JPEG files."""

    name = "gimp"
    supported_formats = ["png", "jpg", "jpeg"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        meta = dict(seed.metadata)
        meta.update({k: v for k, v in _image_meta(seed.local_path).items() if v not in ("", None)})
        if seed.tags:
            meta["tags"] = list(seed.tags)
        (output_dir / f"{seed.seed_id}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return meta

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        name = Path(seed.local_path).name
        stem = Path(seed.local_path).stem
        source_vm_path = f"/home/user/Documents/{name}"
        project_vm_path = f"/home/user/Documents/{stem}.gimp-cli.json"
        export_vm_path = f"/home/user/Documents/{stem}_result.png"
        return {
            "source_vm_path": source_vm_path,
            "launch_vm_path": source_vm_path,
            "prepared_blend_vm_path": project_vm_path,
            "project_vm_path": project_vm_path,
            "export_vm_path": export_vm_path,
        }

    def _default_app_launch_command(self, paths: dict[str, str]) -> list[str]:
        return ["gimp", paths["launch_vm_path"]]

    def build_seed_resource_spec(self, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        spec = super().build_seed_resource_spec(seed)
        spec.update(
            {
                "project_vm_path": paths["project_vm_path"],
                "prepared_cli_project_path": paths["project_vm_path"],
                "required_result_vm_path": paths["export_vm_path"],
            }
        )
        return spec

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        spec = super().build_light_setup_spec(seed)
        spec["prepared_cli_project_path"] = paths["project_vm_path"]
        spec["required_result_vm_path"] = paths["export_vm_path"]
        spec["setup_notes"] = (
            "The seed image is uploaded and opened in GIMP for visual grounding. "
            "prepare_seed_on_vm also creates a matching cli-anything-gimp sidecar "
            f"project at {paths['project_vm_path']}. Agents should edit that sidecar "
            f"and export the scored raster result to {paths['export_vm_path']}."
        )
        spec["files_prepared_by_adapter"] = [
            {
                "path": paths["project_vm_path"],
                "kind": "gimp_cli_project",
                "source": paths["source_vm_path"],
            }
        ]
        return spec

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        vm.shell("mkdir -p /home/user/Documents", wait=0)
        if not vm.upload_file(seed.local_path, paths["source_vm_path"]):
            raise RuntimeError(f"Failed to upload seed to VM: {seed.local_path}")

        project_json = json.dumps(_project_doc(seed, paths), ensure_ascii=False, indent=2)
        quoted_project = shlex.quote(paths["project_vm_path"])
        vm.shell(f"cat > {quoted_project} <<'JSON'\n{project_json}\nJSON", wait=0)
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        image = shlex.quote(vm_paths["launch_vm_path"])
        return (
            "DISPLAY=:0 bash -lc "
            + shlex.quote(
                "if command -v gimp >/dev/null 2>&1; then "
                f"gimp -n {image} --batch-interpreter=plug-in-script-fu-eval "
                "--batch='(plug-in-script-fu-server 1 \"127.0.0.1\" 10008 \"/tmp/gimp-script-fu-server.log\")' "
                ">/tmp/gimp.log 2>&1 & "
                "else "
                f"gimp-2.10 -n {image} --batch-interpreter=plug-in-script-fu-eval "
                "--batch='(plug-in-script-fu-server 1 \"127.0.0.1\" 10008 \"/tmp/gimp-script-fu-server.log\")' "
                ">/tmp/gimp.log 2>&1 & "
                "fi"
            )
        )

    def build_kill_cmd(self) -> str:
        return "pkill -9 -f 'gimp|gimp-2.10' || true"

    def get_app_launch_wait(self) -> float:
        return 30.0

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        hints = seed.metadata.get("task_hints") or []
        hint_text = ", ".join(str(h) for h in hints[:5]) if isinstance(hints, list) else str(hints)
        return (
            f"Explore this GIMP image seed: {seed.seed_id}. "
            f"The image is open at {vm_paths['launch_vm_path']}; the CLI project sidecar is "
            f"{vm_paths['project_vm_path']}. Focus on image-editing operations that produce "
            "visible exported changes: crop/resize, filters, blur/redaction, labels, rectangles, "
            "borders, recoloring, layers, and export. "
            f"Seed-specific task hints: {hint_text or 'inspect the image and choose visible edits'}."
        )

    def get_app_description(self) -> str:
        return (
            "GIMP is a raster image editor for PNG, JPEG, and layered image workflows. "
            "Typical operations include cropping, scaling, changing canvas size, adding layers, "
            "drawing text or rectangles, applying filters such as brightness, contrast, saturation, "
            "blur, sharpen, grayscale, invert, and exporting the final image. In this pipeline, "
            "the GUI opens the seed image for visual grounding while cli-anything-gimp edits a "
            ".gimp-cli.json sidecar project and renders the final exported PNG/JPEG result."
        )

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        return [
            {
                "name": "gimp_image_structure",
                "prompt": (
                    "Goal: inspect the visible seed image, canvas dimensions, layers panel, and "
                    "obvious editable regions. Prioritize crop/resize/canvas info, layer list, "
                    "and media probe/histogram style tools."
                ),
            },
            {
                "name": "gimp_visual_edits",
                "prompt": (
                    "Goal: explore reliable visible edits: filters, brightness/contrast/saturation, "
                    "blur/redaction, draw text, draw rectangles, and layer opacity/offset changes. "
                    "Target tool families: gimp_filter_*, gimp_draw_*, gimp_layer_*."
                ),
            },
            {
                "name": "gimp_export",
                "prompt": (
                    "Goal: export the edited project to /home/user/Documents/<seed>_result.png and "
                    "verify the exported image exists. Target tool family: gimp_export_render."
                ),
            },
        ]

    def get_synthesis_prompt(self) -> str:
        return GIMP_SYNTHESIS_PROMPT

    def get_cli_registry(self) -> list[dict[str, Any]]:
        from task_weave.synthesis.cli_tools import load_cli_registry

        return load_cli_registry("gimp")

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **GIMP CLI project model:**\n"
            "  The GUI opens the original seed image for visual grounding. CLI edits are made\n"
            "  to `/home/user/Documents/<seed_stem>.gimp-cli.json`, then rendered to an\n"
            "  exported image such as `/home/user/Documents/<seed_stem>_result.png`.\n"
            "  The GIMP GUI will NOT automatically show CLI sidecar edits. After CLI edits,\n"
            "  always run `export render <result_path> --format png --overwrite` and, if you\n"
            "  need visual confirmation, open the exported result in GIMP or inspect it with\n"
            "  `gimp_media_probe` / `gimp_media_histogram`. The exported file is what will be scored."
        )

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return GIMP_TOOL_SEMANTIC_TOKENS

    def finalize_tool_pool(self, tool_pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Prevent explored GUI phrases from implying unsupported inpainting.

        The formal CLI has layer/filter removal, but it does not have
        content-aware fill, clone/heal, or clean object removal. Exploration can
        produce merged GUI descriptions such as "select by color and delete" or
        "scratch removal"; keep the tool only when it maps to a real CLI action,
        but strip unsupported removal language so task synthesis does not ask
        for seamless background reconstruction.
        """
        unsupported_terms = (
            "content-aware",
            "content aware",
            "clone",
            "healing",
            "heal ",
            "inpaint",
            "seamless",
            "clean background",
            "scratch removal",
            "delete selected",
            "select by color and delete",
            "remove sticker",
            "remove sale sticker",
            "remove object",
        )
        sanitized: list[dict[str, Any]] = []
        for tool in tool_pool:
            item = dict(tool)
            merged = [str(x) for x in item.get("merged_from", []) or []]
            item["merged_from"] = [
                x for x in merged
                if not any(term in x.lower() for term in unsupported_terms)
            ]
            desc = str(item.get("description", "") or "")
            if any(term in desc.lower() for term in unsupported_terms):
                name = str(item.get("name", "") or "")
                if name in {"gimp_draw_rect", "gimp_live_draw_rect"}:
                    item["description"] = (
                        "Draw a visible filled or outlined rectangle on a layer. "
                        "Use it for highlights, labels, borders, redaction boxes, "
                        "or intentional overlays, not for clean object removal."
                    )
                elif name in {"gimp_filter_add", "apply_gaussian_blur"}:
                    item["description"] = (
                        "Apply supported image filters such as brightness, contrast, "
                        "saturation, grayscale, invert, sharpen, or Gaussian blur. "
                        "Use blur for visible redaction, not for clean object removal."
                    )
            sanitized.append(item)
        return sanitized

    def postprocess_task_package(
        self,
        pkg: dict[str, Any],
        seed: SeedRecord,
        tool_chain: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        pkg = dict(pkg)
        instruction = str(pkg.get("instruction", "") or "")
        lower_instruction = instruction.lower()
        stem = Path(seed.local_path).stem
        project = str(seed.metadata.get("prepared_cli_project_path") or f"/home/user/Documents/{stem}.gimp-cli.json")
        result = str(seed.metadata.get("required_result_vm_path") or f"/home/user/Documents/{stem}_result.png")
        lower_meta = json.dumps(seed.metadata, ensure_ascii=False).lower()
        seed_id = str(seed.metadata.get("seed_id") or seed.seed_id)

        def _set_expected(operation: str, **rules: Any) -> None:
            pkg["expected"] = {
                "type": "rule",
                "rules": {
                    "operation": operation,
                    **rules,
                },
            }
            pkg["result_vm_path"] = result

        def _rewrite_event_banner() -> dict[str, Any]:
            regions = seed.metadata.get("stable_edit_regions") or {}
            banner = regions.get("sold_out_banner") or {
                "x1": 200,
                "y1": 650,
                "x2": 1000,
                "y2": 800,
                "fill": "#FF5A4F",
                "text": "SOLD OUT",
                "text_x": 450,
                "text_y": 695,
            }
            x1, y1, x2, y2 = banner["x1"], banner["y1"], banner["x2"], banner["y2"]
            fill = banner.get("fill", "#FF5A4F")
            text = banner.get("text", "SOLD OUT")
            tx, ty = banner.get("text_x", x1 + 250), banner.get("text_y", y1 + 45)
            pkg["instruction"] = (
                f"Add a filled coral rectangular banner in the empty middle area of the "
                f"Night Market poster at approximately x={x1}..{x2}, y={y1}..{y2}, "
                f"place white text \"{text}\" on the banner, then export the final "
                f"image to {result}."
            )
            pkg["task_guidance"] = (
                f"Use the prepared CLI project at `{project}`. Draw a filled rectangle "
                f"with `cli-anything-gimp --json --project \"{project}\" draw rect "
                f"--layer 0 --x1 {x1} --y1 {y1} --x2 {x2} --y2 {y2} --fill '{fill}'`. "
                f"Add the banner text with `cli-anything-gimp --json --project \"{project}\" "
                f"draw text --layer 0 --text \"{text}\" --x {tx} --y {ty} --font \"Sans Bold\" "
                f"--size 64 --color '#FFFFFF'`. Export with `cli-anything-gimp --json "
                f"--project \"{project}\" export render \"{result}\" --format png --overwrite`."
            )
            pkg["why_this_task_fits_this_seed"] = (
                "The seed has a large empty middle poster region with stable coordinates, "
                "so a filled banner plus text is a robust flat-raster edit."
            )
            _set_expected(
                "draw_stable_sold_out_banner",
                rectangle={"x1": x1, "y1": y1, "x2": x2, "y2": y2},
                text=text,
            )
            return pkg

        def _rewrite_sticker_outline() -> dict[str, Any]:
            regions = seed.metadata.get("stable_edit_regions") or {}
            box = regions.get("sticker_box") or {
                "x1": 945,
                "y1": 595,
                "x2": 1240,
                "y2": 865,
                "outline": "#FFD400",
                "width": 10,
            }
            x1, y1, x2, y2 = box["x1"], box["y1"], box["x2"], box["y2"]
            outline = box.get("outline", "#FFD400")
            width = box.get("width", 10)
            pkg["instruction"] = (
                f"Draw a bright yellow rectangular outline around the visible 20% OFF sale "
                f"sticker using the stable bounding box x={x1}..{x2}, y={y1}..{y2}, "
                f"then export the final image to {result}."
            )
            pkg["task_guidance"] = (
                f"Use the prepared CLI project at `{project}`. Draw only a visible rectangular "
                f"outline around the sticker; do not recolor the circular sticker. Run "
                f"`cli-anything-gimp --json --project \"{project}\" draw rect --layer 0 "
                f"--x1 {x1} --y1 {y1} --x2 {x2} --y2 {y2} --outline '{outline}' --width {width}`. "
                f"Export with `cli-anything-gimp --json --project \"{project}\" export render "
                f"\"{result}\" --format png --overwrite`."
            )
            pkg["why_this_task_fits_this_seed"] = (
                "The sale sticker is baked into a flat JPEG, so a coordinate-stable "
                "rectangular outline is more reliable than masked circular recoloring."
            )
            _set_expected(
                "draw_stable_sticker_outline",
                rectangle={"x1": x1, "y1": y1, "x2": x2, "y2": y2},
                outline=outline,
                width=width,
            )
            return pkg

        unstable_event_terms = (
            "change the date",
            "change date",
            "replace the date",
            "update the night market poster to reflect a new event schedule",
            "change the time",
            "replace the time",
            "recolor the golden crescent moon",
            "recolor the crescent moon",
        )
        if seed_id == "gimp_001" and any(term in lower_instruction for term in unstable_event_terms):
            return _rewrite_event_banner()

        unstable_sticker_terms = (
            "recolor the red 20% off sale sticker",
            "recolor the red circular 20% off",
            "recolor the red sale sticker",
            "recolor the visible sale sticker",
            "recolor the sticker",
            "bright orange",
            "circular 20% off",
        )
        if seed_id == "gimp_002" and any(term in lower_instruction for term in unstable_sticker_terms):
            return _rewrite_sticker_outline()

        forbidden = (
            "remove sale sticker",
            "remove the sale sticker",
            "remove sticker",
            "remove the sticker",
            "clean background",
            "clean the background",
            "content-aware",
            "content aware",
            "clone stamp",
            "healing brush",
            "seamless",
        )
        if not any(token in lower_instruction for token in forbidden):
            return pkg

        if "sale sticker" in lower_meta or "20% off" in lower_meta or "sticker" in lower_meta:
            return _rewrite_sticker_outline()
        return pkg

    def get_setup_review_prompt(self) -> str:
        return """\
You are a quality reviewer for GIMP raster-image benchmark tasks.

You are looking at a GIMP window that has just been set up with the seed image.
The seed image should be visible in the GUI for grounding. A prepared
cli-anything-gimp sidecar project also exists at the seed-specific
`/home/user/Documents/<seed_stem>.gimp-cli.json` path, and the scored output
should be an exported raster image under `/home/user/Documents/`.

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

Check these aspects:
1. TARGET VISIBILITY: Are objects, regions, text, or colors mentioned in the
   instruction actually present in the current seed image or seed metadata?
2. PATH CORRECTNESS: Does the task guidance use the current seed's prepared
   `.gimp-cli.json` sidecar and the current seed's `<seed_stem>_result.png`
   export path, rather than `seed.gimp-cli.json`, `seed_result.png`, or a path
   from another seed?
3. OPERATION FEASIBILITY: Can the requested crop, resize, filter, layer, text,
   rectangle, redaction, recolor, or export operation be done with the listed
   GIMP CLI tools and/or visible GUI?
4. SPECIFICITY: Is the requested visual end state measurable from the exported
   raster result without relying on subjective taste or exact OCR?
5. VERIFIER LOGIC: Does the verifier inspect only the `result` argument and
   optional values from `expected`, and does it check properties consistent with
   the instruction?
6. CLI FEASIBILITY: If guidance contains CLI commands, are the tool names,
   parameters, project path, and output path compatible with the available
   cli-anything-gimp usage patterns?

A screenshot of the current GIMP state is provided with each message.
You have up to 8 actions. Available action types:
- shell: Run a shell command for inspection (read-only commands like ls, file,
  python/Pillow probes, or cli-anything-gimp info/list/probe commands).
- gui: Perform a GUI action to inspect the already-open image.
- decide: Output your final JSON verdict.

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

    def get_procedural_tokens(self) -> tuple[str, ...]:
        return ("step 1", "step 2", "first,", "then,", "next,", "finally,", "click ")

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        return ("selected layer", "active tool", "current selection", "zoom level")

    def validate_export_task(self, pkg: dict[str, Any]) -> list[str]:
        result_vm_path = str(pkg.get("result_vm_path", "") or "")
        if not result_vm_path.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff")):
            return [
                "gimp tasks must set result_vm_path to an exported raster image "
                f"under /home/user/Documents/, got {result_vm_path!r}"
            ]
        return []
