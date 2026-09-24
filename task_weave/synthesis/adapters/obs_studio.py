"""Adapter for OBS Studio scene-collection JSON seeds."""

from __future__ import annotations

import json
import shlex
from html import escape
from pathlib import Path
from typing import Any

from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.seed_manifest import SeedRecord


_CLI_BIN = "/home/user/.local/bin/cli-anything-obs-studio"


OBS_STUDIO_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "obs_project_info": ("info", "inspect", "project", "scene collection"),
    "obs_project_json": ("json", "inspect", "raw"),
    "obs_project_save": ("save", "persist", "write"),
    "obs_scene_add": ("scene", "add", "create"),
    "obs_scene_remove": ("scene", "remove", "delete"),
    "obs_scene_duplicate": ("scene", "duplicate", "copy"),
    "obs_scene_set_active": ("active", "switch", "scene"),
    "obs_scene_list": ("scene", "list", "inspect"),
    "obs_source_add": ("source", "add", "camera", "browser", "text", "image"),
    "obs_source_remove": ("source", "remove", "delete"),
    "obs_source_duplicate": ("source", "duplicate", "copy"),
    "obs_source_set": ("source", "rename", "visible", "lock", "opacity", "rotation"),
    "obs_source_transform": ("move", "resize", "crop", "rotate", "transform"),
    "obs_source_list": ("source", "list", "inspect"),
    "obs_filter_add": ("filter", "effect", "chroma", "compressor", "gain"),
    "obs_filter_remove": ("filter", "remove", "delete"),
    "obs_filter_set": ("filter", "parameter", "adjust", "set"),
    "obs_filter_list": ("filter", "list", "inspect"),
    "obs_filter_available": ("available", "filter", "effect"),
    "obs_audio_add": ("audio", "add", "microphone", "desktop"),
    "obs_audio_remove": ("audio", "remove", "delete"),
    "obs_audio_volume": ("audio", "volume", "level"),
    "obs_audio_mute": ("audio", "mute", "silence"),
    "obs_audio_unmute": ("audio", "unmute", "enable"),
    "obs_audio_monitor": ("audio", "monitoring", "monitor"),
    "obs_audio_list": ("audio", "list", "mixer"),
    "obs_transition_add": ("transition", "add", "fade", "stinger"),
    "obs_transition_remove": ("transition", "remove", "delete"),
    "obs_transition_set_active": ("transition", "active", "switch"),
    "obs_transition_duration": ("transition", "duration", "milliseconds"),
    "obs_transition_list": ("transition", "list", "inspect"),
    "obs_output_streaming": ("streaming", "service", "server", "key"),
    "obs_output_recording": ("recording", "format", "quality", "path"),
    "obs_output_settings": ("resolution", "fps", "bitrate", "encoder", "preset"),
    "obs_output_info": ("output", "settings", "inspect"),
    "obs_output_presets": ("preset", "encoding", "list"),
}


OBS_STUDIO_SYNTHESIS_PROMPT = """\
You synthesize OSWorld file-based tasks for OBS Studio scene-collection editing.

You are given:
- a specific OBS scene-collection JSON seed
- screenshots/support context from exploring OBS Studio on related seeds
- a tool chain that the task should naturally require

The seed is prepared in the VM as both the original JSON and a normalized
CLI-editable scene collection. The authoritative CLI project path is
`/home/user/Documents/<seed_id>.obs-cli.json`. The scored result must be saved
as `/home/user/Documents/<seed_id>_result.obs-cli.json`; verifiers should inspect
only that result file.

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
1. The instruction must be a natural end-state OBS configuration request, not
   click-by-click directions.
2. Set `related_apps` to ["obs_studio"].
3. Set `result_vm_path` to the current seed's required result path:
   `/home/user/Documents/<seed_id>_result.obs-cli.json`.
4. `task_guidance` must mention the exact CLI project path and result path, and
   must use only listed `cli-anything-obs-studio` commands.
5. The final result-producing action must save the project to the result path:
   `cli-anything-obs-studio --json --project "<project>" project save "<result>"`.
6. Prefer reliable, JSON-verifiable tasks: add/rename/duplicate scenes, change
   active scene, add/remove/reorder-like source edits by supported commands,
   move/resize/crop/rotate sources, toggle visibility/lock/opacity, add filters,
   configure audio sources/mute/volume/monitoring, configure transitions, and
   update output/recording/streaming settings.
7. Do not require actual recording, streaming, webcam/device availability,
   rendered pixels, or OBS websocket connectivity.
8. The verifier must use Python stdlib JSON/file checks only. Award partial
   credit for independent requested changes and return 0.0 for missing/invalid
   result files.
9. Do not write procedural instructions like "Step 1" or "then click". Put
   implementation hints in `task_guidance`, not in `instruction`.
10. The task must match the current seed's scene names, source names, source
    kinds, canvas size, and observation hints.

Good task families:
- clean up a streaming layout by hiding/removing duplicate sources and resizing overlays
- add a browser/text/image/color source to a named scene with a concrete transform
- add chroma key/color correction/crop/gain/compressor filters to an existing source
- configure audio mixer volume, mute state, and monitoring for named audio sources
- create BRB/Starting/Ending/Interview scenes and set a suitable active scene
- update recording format/quality, output resolution/FPS/bitrate, or transition duration

Return JSON only. Required shape:
{
  "instruction": "Natural end-state OBS Studio task including the required result filename.",
  "task_guidance": "Concise hint with exact CLI project and result paths.",
  "why_this_task_fits_this_seed": "...",
  "tool_chain": [
    {"name": "obs_source_transform", "mode": "cli", "purpose": "..."},
    {"name": "obs_project_save", "mode": "cli", "purpose": "..."}
  ],
  "cli_tools": [],
  "verifier_code": "import json, os\\n\\ndef verify(result, expected, **kwargs):\\n    if not result or not os.path.exists(result):\\n        return 0.0\\n    try:\\n        data = json.load(open(result))\\n    except Exception:\\n        return 0.0\\n    return 0.0",
  "expected": {"type": "rule", "rules": {}},
  "result_vm_path": "/home/user/Documents/<seed_id>_result.obs-cli.json",
  "related_apps": ["obs_studio"]
}
"""


_SOURCE_KIND_MAP = {
    "audio_input_capture": "audio_input",
    "audio_output_capture": "audio_output",
    "browser_source": "browser",
    "color_source": "color",
    "display_capture": "display_capture",
    "game_capture": "window_capture",
    "image_source": "image",
    "media_source": "media",
    "text_gdiplus": "text",
    "text_ft2_source": "text",
    "video_capture_device": "video_capture",
    "window_capture": "window_capture",
}


def _safe_source_name(seed: SeedRecord) -> str:
    return f"{seed.seed_id}.json"


def _load_seed_json(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"OBS seed must be a JSON object: {path}")
    return data


def _source_from_seed(raw: dict[str, Any], source_id: int) -> dict[str, Any]:
    transform = raw.get("transform") if isinstance(raw.get("transform"), dict) else {}
    kind = str(raw.get("kind") or raw.get("type") or "color")
    source_type = _SOURCE_KIND_MAP.get(kind, kind if kind in _SOURCE_KIND_MAP.values() else "color")
    width = int(transform.get("width") or 1920)
    height = int(transform.get("height") or 1080)
    if width <= 0:
        width = 1
    if height <= 0:
        height = 1
    settings: dict[str, Any] = {}
    if source_type == "text":
        settings["text"] = raw.get("text") or raw.get("name") or "Text"
    elif source_type == "browser":
        settings["url"] = raw.get("url") or "https://example.com"
    elif source_type == "color":
        settings["color"] = raw.get("color") or "#000000"
    return {
        "id": source_id,
        "name": str(raw.get("name") or f"Source {source_id}"),
        "type": source_type,
        "visible": bool(raw.get("visible", True)),
        "locked": bool(raw.get("locked", False)),
        "position": {
            "x": float(transform.get("x") or 0),
            "y": float(transform.get("y") or 0),
        },
        "size": {"width": width, "height": height},
        "crop": {"top": 0, "bottom": 0, "left": 0, "right": 0},
        "rotation": float(raw.get("rotation") or 0),
        "opacity": float(raw.get("opacity", 1.0)),
        "filters": list(raw.get("filters") or []),
        "settings": settings,
        "seed_kind": kind,
        "agent_notes": raw.get("agent_notes", ""),
    }


def _normalized_project(seed: SeedRecord, raw: dict[str, Any]) -> dict[str, Any]:
    canvas = raw.get("canvas") if isinstance(raw.get("canvas"), dict) else {}
    scenes: list[dict[str, Any]] = []
    source_id = 0
    for idx, scene in enumerate(raw.get("scenes") or []):
        if not isinstance(scene, dict):
            continue
        sources = []
        for raw_source in scene.get("sources") or []:
            if not isinstance(raw_source, dict):
                continue
            sources.append(_source_from_seed(raw_source, source_id))
            source_id += 1
        scenes.append({"id": idx, "name": str(scene.get("name") or f"Scene {idx + 1}"), "sources": sources})
    if not scenes:
        scenes = [{"id": 0, "name": "Scene", "sources": []}]
    return {
        "version": "1.0",
        "name": str(raw.get("name") or seed.metadata.get("title") or seed.seed_id),
        "settings": {
            "output_width": int(canvas.get("base_width") or canvas.get("width") or 1920),
            "output_height": int(canvas.get("base_height") or canvas.get("height") or 1080),
            "fps": int(canvas.get("fps") or 30),
            "video_bitrate": int(raw.get("video_bitrate") or 6000),
            "audio_bitrate": int(raw.get("audio_bitrate") or 160),
            "encoder": str(raw.get("encoder") or "x264"),
        },
        "scenes": scenes,
        "transitions": [
            {"name": "Cut", "type": "cut", "duration": 0},
            {"name": "Fade", "type": "fade", "duration": 300},
        ],
        "active_scene": int(raw.get("active_scene") or 0),
        "audio_sources": list(raw.get("audio_sources") or []),
        "streaming": {"service": "twitch", "server": "auto", "key": ""},
        "recording": {"path": "/home/user/Videos", "format": "mkv", "quality": "high"},
        "metadata": {
            "software": "cli-anything-obs-studio 1.0",
            "seed_id": seed.seed_id,
            "source_seed_path": f"/home/user/Documents/{_safe_source_name(seed)}",
            "summary": seed.metadata.get("summary") or raw.get("note") or "",
        },
    }


def _preview_html(seed: SeedRecord, project: dict[str, Any], paths: dict[str, str]) -> str:
    settings = project.get("settings", {})
    scenes = project.get("scenes", [])
    rows: list[str] = []
    for scene_idx, scene in enumerate(scenes):
        for source_idx, source in enumerate(scene.get("sources", [])):
            pos = source.get("position", {})
            size = source.get("size", {})
            rows.append(
                "<tr>"
                f"<td>{scene_idx}</td>"
                f"<td>{escape(str(scene.get('name', '')))}</td>"
                f"<td>{source_idx}</td>"
                f"<td>{escape(str(source.get('name', '')))}</td>"
                f"<td>{escape(str(source.get('type', '')))}</td>"
                f"<td>{escape(str(source.get('visible', True)))}</td>"
                f"<td>{escape(str(pos.get('x', 0)))},{escape(str(pos.get('y', 0)))}</td>"
                f"<td>{escape(str(size.get('width', 0)))}x{escape(str(size.get('height', 0)))}</td>"
                f"<td>{len(source.get('filters', []))}</td>"
                "</tr>"
            )
    scene_cards = "\n".join(
        "<section class='scene'>"
        f"<h2>{escape(str(scene.get('name', f'Scene {idx}')))}</h2>"
        f"<p>{len(scene.get('sources', []))} source(s)</p>"
        "</section>"
        for idx, scene in enumerate(scenes)
    )
    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>OBS Scene Collection Preview - {escape(seed.seed_id)}</title>
  <style>
    body {{ margin: 0; font-family: sans-serif; background: #202124; color: #f1f3f4; }}
    header {{ padding: 18px 24px; background: #111315; border-bottom: 1px solid #3c4043; }}
    main {{ display: grid; grid-template-columns: 1.2fr 1fr; gap: 18px; padding: 18px 24px; }}
    .panel {{ background: #2b2d30; border: 1px solid #4a4d51; padding: 16px; border-radius: 6px; }}
    .preview {{ aspect-ratio: 16 / 9; background: #0b0c0d; position: relative; overflow: hidden; }}
    .source {{ position: absolute; border: 2px solid #7dd3fc; background: rgba(14, 165, 233, .15); font-size: 12px; padding: 4px; box-sizing: border-box; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
    th, td {{ border-bottom: 1px solid #4a4d51; padding: 6px; text-align: left; }}
    h1, h2, p {{ margin: 0 0 10px; }}
    code {{ color: #a7f3d0; }}
  </style>
</head>
<body>
  <header>
    <h1>OBS Scene Collection Preview: {escape(str(project.get('name', seed.seed_id)))}</h1>
    <p>CLI project: <code>{escape(paths['project_vm_path'])}</code> | result: <code>{escape(paths['result_vm_path'])}</code></p>
    <p>Canvas: {escape(str(settings.get('output_width', 1920)))}x{escape(str(settings.get('output_height', 1080)))} @ {escape(str(settings.get('fps', 30)))} fps</p>
  </header>
  <main>
    <div class="panel">
      <h2>Preview Canvas</h2>
      <div class="preview">
        {''.join(_source_box(source, settings) for scene in scenes[:1] for source in scene.get('sources', []))}
      </div>
    </div>
    <div class="panel">
      <h2>Scenes</h2>
      {scene_cards}
    </div>
    <div class="panel" style="grid-column: 1 / -1;">
      <h2>Sources</h2>
      <table>
        <thead><tr><th>Scene #</th><th>Scene</th><th>Source #</th><th>Name</th><th>Type</th><th>Visible</th><th>Position</th><th>Size</th><th>Filters</th></tr></thead>
        <tbody>{''.join(rows)}</tbody>
      </table>
    </div>
  </main>
</body>
</html>
"""


def _source_box(source: dict[str, Any], settings: dict[str, Any]) -> str:
    canvas_w = max(int(settings.get("output_width") or 1920), 1)
    canvas_h = max(int(settings.get("output_height") or 1080), 1)
    pos = source.get("position", {})
    size = source.get("size", {})
    left = max(0.0, min(100.0, float(pos.get("x") or 0) / canvas_w * 100))
    top = max(0.0, min(100.0, float(pos.get("y") or 0) / canvas_h * 100))
    width = max(2.0, min(100.0 - left, float(size.get("width") or 1) / canvas_w * 100))
    height = max(2.0, min(100.0 - top, float(size.get("height") or 1) / canvas_h * 100))
    return (
        f"<div class='source' style='left:{left:.2f}%;top:{top:.2f}%;width:{width:.2f}%;height:{height:.2f}%;'>"
        f"{escape(str(source.get('name', 'Source')))}<br>{escape(str(source.get('type', '')))}"
        "</div>"
    )


@register_adapter
class ObsStudioAdapter(AppAdapter):
    """Adapter for OBS Studio, backed by a CLI-editable scene-collection JSON."""

    name = "obs_studio"
    supported_formats = ["obs_scene_collection_json", "json"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        raw = _load_seed_json(seed.local_path)
        project = _normalized_project(seed, raw)
        scene_names = [scene.get("name", "") for scene in project["scenes"]]
        source_names = [
            source.get("name", "")
            for scene in project["scenes"]
            for source in scene.get("sources", [])
        ]
        source_types = sorted({
            str(source.get("type", ""))
            for scene in project["scenes"]
            for source in scene.get("sources", [])
            if source.get("type")
        })
        meta = {
            "introspection_source": "obs_scene_collection_json",
            "prepared_cli_project_path": f"/home/user/Documents/{seed.seed_id}.obs-cli.json",
            "required_result_vm_path": f"/home/user/Documents/{seed.seed_id}_result.obs-cli.json",
            "forbidden_output_paths": ["/home/user/Documents/result.json", "/home/user/Documents/result.obs-cli.json"],
            "scene_count": len(project["scenes"]),
            "source_count": len(source_names),
            "scene_names": scene_names,
            "source_names": source_names,
            "source_kinds": source_types,
            "canvas": project["settings"],
        }
        for key, value in seed.metadata.items():
            meta.setdefault(key, value)
        (output_dir / f"{seed.seed_id}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return meta

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        return {
            "source_vm_path": f"/home/user/Documents/{_safe_source_name(seed)}",
            "project_vm_path": f"/home/user/Documents/{seed.seed_id}.obs-cli.json",
            "preview_vm_path": f"/home/user/Documents/{seed.seed_id}_obs_preview.html",
            "launch_vm_path": f"/home/user/Documents/{seed.seed_id}.obs-cli.json",
            "result_vm_path": f"/home/user/Documents/{seed.seed_id}_result.obs-cli.json",
        }

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        raw = _load_seed_json(seed.local_path)
        project = _normalized_project(seed, raw)
        project_json = json.dumps(project, ensure_ascii=False, indent=2)
        preview_html = _preview_html(seed, project, paths)
        vm.shell("mkdir -p /home/user/Documents /home/user/Videos", wait=0)
        if not vm.upload_file(seed.local_path, paths["source_vm_path"]):
            raise RuntimeError(f"Failed to upload OBS seed to VM: {seed.local_path}")
        quoted_project = shlex.quote(paths["project_vm_path"])
        vm.shell(f"cat > {quoted_project} <<'JSON'\n{project_json}\nJSON", wait=0)
        quoted_preview = shlex.quote(paths["preview_vm_path"])
        vm.shell(f"cat > {quoted_preview} <<'HTML'\n{preview_html}\nHTML", wait=0)
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        return (
            "DISPLAY=:0 bash -lc "
            + shlex.quote(
                "if command -v obs >/dev/null 2>&1; then "
                "obs --disable-shutdown-check --minimize-to-tray >/tmp/obs-studio.log 2>&1 & "
                "elif command -v xdg-open >/dev/null 2>&1; then "
                f"xdg-open {shlex.quote(vm_paths['preview_vm_path'])} >/tmp/obs-studio.log 2>&1 & "
                "fi"
            )
        )

    def _default_app_launch_command(self, paths: dict[str, str]) -> list[str]:
        return ["obs"]

    def build_kill_cmd(self) -> str:
        return "pkill -9 -f 'obs|obs-studio|firefox' || true"

    def get_app_launch_wait(self) -> float:
        return 18.0

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        scene_names = seed.metadata.get("scene_names") or []
        source_names = seed.metadata.get("source_names") or []
        hints = seed.metadata.get("observation_hints") or []
        return (
            f"Explore this OBS Studio seed: {seed.seed_id}. The original seed JSON is at "
            f"{vm_paths['source_vm_path']} and the CLI-editable scene collection is at "
            f"{vm_paths['project_vm_path']}. Scored results should be saved to "
            f"{vm_paths['result_vm_path']}. Focus on reliable scene collection operations: "
            "scene/source inspection, source transforms, visibility, filters, audio mixer, "
            "transitions, output settings, and project save/export. "
            f"Known scenes: {', '.join(scene_names[:6]) if isinstance(scene_names, list) else scene_names}. "
            f"Known sources: {', '.join(source_names[:8]) if isinstance(source_names, list) else source_names}. "
            f"Seed hints: {'; '.join(hints[:4]) if isinstance(hints, list) else hints}."
        )

    def get_app_description(self) -> str:
        return (
            "OBS Studio is used to build scene collections for live streaming and recording. "
            "A scene collection contains named scenes, each with ordered sources such as "
            "display capture, window capture, browser, image, text, color, media, camera, "
            "and audio capture sources. Users commonly move and resize sources on the "
            "preview canvas, hide or lock sources, add filters such as chroma key, crop, "
            "color correction, gain, compressor, and noise suppression, configure audio "
            "mixer levels and monitoring, choose transitions, and set output recording or "
            "streaming parameters. In this pipeline, cli-anything-obs-studio edits a JSON "
            "scene collection and the verifier checks the saved result JSON."
        )

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        return [
            {
                "name": "obs_scene_source_state",
                "prompt": (
                    "Goal: inspect the prepared OBS scene collection. Prioritize project info, "
                    "scene list, source list, source names/types, active scene, and canvas settings. "
                    "Target tool families: obs_project_*, obs_scene_*, obs_source_list."
                ),
            },
            {
                "name": "obs_layout_filters_audio",
                "prompt": (
                    "Goal: explore reliable OBS edits: source transform/visibility/opacity, "
                    "video filters, audio mixer volume/mute/monitoring, and source additions. "
                    "Target tool families: obs_source_*, obs_filter_*, obs_audio_*."
                ),
            },
            {
                "name": "obs_output_transition_save",
                "prompt": (
                    "Goal: explore transition and output configuration and save the edited "
                    "scene collection to /home/user/Documents/<seed_id>_result.obs-cli.json. "
                    "Target tool families: obs_transition_*, obs_output_*, obs_project_save."
                ),
            },
        ]

    def get_synthesis_prompt(self) -> str:
        return OBS_STUDIO_SYNTHESIS_PROMPT

    def get_cli_registry(self) -> list[dict[str, Any]]:
        from task_weave.synthesis.cli_tools import load_cli_registry

        return load_cli_registry("obs-studio")

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **OBS Studio CLI project model:**\n"
            "  CLI edits are made to `/home/user/Documents/<seed_id>.obs-cli.json` and\n"
            "  must be saved to `/home/user/Documents/<seed_id>_result.obs-cli.json`.\n"
            "  The running OBS GUI may not show sidecar JSON edits. This is expected; the\n"
            "  saved result JSON is what will be scored. After CLI edits, always run\n"
            "  `cli-anything-obs-studio --json --project <project> project save <result>`\n"
            "  and inspect CLI stdout/JSON before terminating."
        )

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return OBS_STUDIO_TOOL_SEMANTIC_TOKENS

    def validate_export_task(self, pkg: dict[str, Any]) -> list[str]:
        result_vm_path = str(pkg.get("result_vm_path", "") or "")
        if not result_vm_path.endswith(".obs-cli.json"):
            return [f"OBS Studio result_vm_path must end with .obs-cli.json, got {result_vm_path!r}"]
        if not result_vm_path.startswith("/home/user/Documents/"):
            return [f"OBS Studio result_vm_path must be under /home/user/Documents/, got {result_vm_path!r}"]
        return []
