"""Adapter for Kdenlive video-editing seeds."""

from __future__ import annotations

import json
import base64
import shlex
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict

from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.seed_manifest import SeedRecord


_CLI_BIN = "/home/user/.local/bin/cli-anything-kdenlive"


KDENLIVE_SYNTHESIS_PROMPT = """\
You synthesize OSWorld file-based tasks for Kdenlive non-linear video editing.

You are given:
- a specific WEBM/MP4 seed video that will exist before the task starts
- screenshots/support context from exploring Kdenlive on related seeds
- a tool chain that the task should naturally require

The seed video is available in `/home/user/Documents/` using a safe seed-id
filename. A companion Kdenlive CLI project file is prepared at
`/home/user/Documents/<seed_id>.kdenlive`.
The CLI project starts with the seed video imported as `clip0` and placed on
video track 0. Use the metadata fields `prepared_cli_project_path` and
`required_result_vm_path` when present; they are authoritative. The final result
is a `.kdenlive`/MLT XML project, not a rendered movie.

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
1. The instruction must be a natural end-state video-editing request and must
   ask for the edited Kdenlive project to be exported to the exact result path.
2. Set `related_apps` to ["kdenlive"].
3. Set `result_vm_path` to the CURRENT seed's `required_result_vm_path` metadata
   value. It should look like `/home/user/Documents/<seed_id>_result.kdenlive`.
   Never derive result paths from long filenames with spaces, and never use a
   generic or cross-seed output path.
4. `task_guidance` must mention the exact prepared project path and exact result
   path from metadata. If a tool-chain step is CLI, use the installed CLI binary
   path in that command, for example
   `/home/user/.local/bin/cli-anything-kdenlive --json --project "/home/user/Documents/<seed_id>.kdenlive" ...`.
   If a tool-chain step is GUI, keep it as a GUI operation in ordinary language
   instead of inventing a CLI alias. Do not create a blank project; the prepared
   project already exists.
5. The final result-producing action must export the project to the requested
   result path. Prefer `export xml -o <result_path>` for file-level export, but
   do not turn GUI-only inspection or fine-tuning steps into fake CLI commands.
6. Prefer tasks that combine reliable file-level edits with GUI-visible or
   GUI-only work when the tool chain contains GUI tools. Good GUI roles include
   previewing the edited clip, visually fine-tuning color/effects, checking the
   title overlay position, editing guide labels/categories in the timeline, or
   opening clip/effect properties for visual confirmation.
7. The verifier must inspect only the `result` argument and optional values from
   `expected`. It should parse the XML text with Python stdlib
   `xml.etree.ElementTree` or do conservative string checks.
8. Do not require exact rendered pixel/video quality or actual MP4 rendering.
9. Do not write procedural instructions like "Step 1, Step 2". Write the desired
   final edit, not click-by-click directions.
10. The task must match the current seed content, duration, and task hints.

Good task families:
- trim the source to a concrete time range and export the Kdenlive project
- create a short highlight segment with fade-in/fade-out filters
- add a guide/marker at a meaningful moment from the timeline metadata
- apply a visible speed, brightness, contrast, saturation, blur, crop, or rotate filter
- split the clip into two segments, move one segment, and add a dissolve

Return JSON only. Required shape:
{
  "instruction": "Natural end-state task, including the export filename.",
  "task_guidance": "Concise implementation hint with exact project/export paths. Include CLI commands only for CLI tools; describe GUI tools as GUI actions.",
  "why_this_task_fits_this_seed": "...",
  "tool_chain": [
    {"name": "kdenlive_timeline_trim", "mode": "cli", "purpose": "..."},
    {"name": "apply_color_correction_effect_to_clip", "mode": "gui", "purpose": "..."},
    {"name": "kdenlive_export_xml", "mode": "cli", "purpose": "..."}
  ],
  "cli_tools": [],
  "verifier_code": "import os\\n\\ndef verify(result, expected, **kwargs):\\n    if not result or not os.path.exists(result):\\n        return 0.0\\n    return 0.0",
  "expected": {"type": "rule", "rules": {}},
  "result_vm_path": "/home/user/Documents/<seed_id>_result.kdenlive",
  "related_apps": ["kdenlive"]
}
"""


KDENLIVE_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "kdenlive_project_info": ("info", "inspect", "project"),
    "kdenlive_project_json": ("json", "inspect", "raw"),
    "kdenlive_project_save": ("save", "persist"),
    "kdenlive_bin_import": ("import", "media", "clip"),
    "kdenlive_bin_list": ("bin", "list", "media"),
    "kdenlive_bin_get": ("clip", "info", "inspect"),
    "kdenlive_timeline_add_track": ("track", "add", "timeline"),
    "kdenlive_timeline_add_clip": ("clip", "place", "timeline", "add"),
    "kdenlive_timeline_trim": ("trim", "in", "out", "cut"),
    "kdenlive_timeline_split": ("split", "cut", "segment"),
    "kdenlive_timeline_move": ("move", "position", "timeline"),
    "kdenlive_timeline_list": ("timeline", "track", "clips", "list"),
    "kdenlive_filter_add": ("filter", "effect", "brightness", "blur", "fade", "speed"),
    "kdenlive_filter_set": ("filter", "parameter", "set"),
    "kdenlive_filter_list": ("filter", "list", "effects"),
    "kdenlive_filter_available": ("available", "effects", "filters"),
    "kdenlive_transition_add": ("transition", "dissolve", "wipe", "slide"),
    "kdenlive_transition_list": ("transition", "list"),
    "kdenlive_guide_add": ("guide", "marker", "label"),
    "kdenlive_guide_list": ("guide", "marker", "list"),
    "kdenlive_export_xml": ("export", "xml", "kdenlive", "result"),
    "kdenlive_export_presets": ("preset", "render", "export"),
    "kdenlive_session_undo": ("undo",),
    "kdenlive_session_redo": ("redo",),
    "kdenlive_session_history": ("history",),
    "kdenlive_session_status": ("status", "session"),
    "kdenlive_gui_apply_effect_to_clip": ("gui", "effect", "visual", "fine", "adjust"),
    "kdenlive_gui_trim_clip_boundary": ("gui", "trim", "boundary", "timeline"),
    "kdenlive_gui_split_clip_at_playhead": ("gui", "split", "playhead", "timeline"),
    "kdenlive_gui_edit_title_overlay": ("gui", "title", "overlay", "position", "text"),
    "kdenlive_gui_edit_guide_marker": ("gui", "guide", "marker", "timeline", "label"),
    "kdenlive_gui_open_clip_properties": ("gui", "clip", "properties", "inspect"),
    "kdenlive_gui_preview_timeline": ("gui", "preview", "playback", "visual"),
    "kdenlive_gui_add_track": ("gui", "track", "add", "timeline"),
}


KDENLIVE_GUI_TOOLS: list[dict[str, Any]] = [
    {
        "name": "kdenlive_gui_apply_effect_to_clip",
        "description": (
            "Use the Kdenlive GUI Effects panel to select a timeline clip and apply or "
            "visually fine-tune an effect such as saturation, white balance, brightness, "
            "contrast, blur, or color correction based on preview feedback."
        ),
        "match": ["effect", "effects panel", "color", "correction", "saturation", "brightness"],
    },
    {
        "name": "kdenlive_gui_trim_clip_boundary",
        "description": (
            "Use the Kdenlive timeline GUI to select a clip and drag its left or right "
            "edge to visually trim the boundary around a meaningful frame."
        ),
        "match": ["trim", "clip", "boundary", "timeline", "edge"],
    },
    {
        "name": "kdenlive_gui_split_clip_at_playhead",
        "description": (
            "Use the Kdenlive timeline GUI to move the playhead to a visual moment and "
            "split the selected clip at that position."
        ),
        "match": ["split", "playhead", "timeline", "clip"],
    },
    {
        "name": "kdenlive_gui_edit_title_overlay",
        "description": (
            "Use the Kdenlive GUI title/timeline controls to inspect a title overlay and "
            "adjust its visible text placement or lower-third positioning."
        ),
        "match": ["title", "overlay", "lower", "third", "text"],
    },
    {
        "name": "kdenlive_gui_edit_guide_marker",
        "description": (
            "Use the Kdenlive timeline GUI to inspect, rename, or adjust a guide/marker "
            "label or category at a visually meaningful moment."
        ),
        "match": ["guide", "marker", "label", "timeline"],
    },
    {
        "name": "kdenlive_gui_open_clip_properties",
        "description": (
            "Use the Kdenlive GUI to open clip properties or effect stack details for the "
            "selected clip and confirm visible duration, source, or applied effects."
        ),
        "match": ["clip", "properties", "effect stack", "inspect"],
    },
    {
        "name": "kdenlive_gui_preview_timeline",
        "description": (
            "Use the Kdenlive monitor and timeline GUI to preview playback around the edit "
            "and visually confirm timing, fades, overlays, or color changes."
        ),
        "match": ["preview", "playback", "monitor", "visual"],
    },
    {
        "name": "kdenlive_gui_add_track",
        "description": (
            "Use the Kdenlive GUI track controls or timeline context menu to add a video "
            "or audio track for overlays, titles, or layered edits."
        ),
        "match": ["add", "video track", "audio track", "timeline"],
    },
]


KDENLIVE_GUI_ALIAS_MAP = {
    "apply_video_effect_to_timeline_clip": "kdenlive_gui_apply_effect_to_clip",
    "apply_video_effect_to_clip": "kdenlive_gui_apply_effect_to_clip",
    "apply_video_effect_to_selected_clip": "kdenlive_gui_apply_effect_to_clip",
    "apply_effect_to_timeline_clip": "kdenlive_gui_apply_effect_to_clip",
    "add_effect_to_timeline_clip": "kdenlive_gui_apply_effect_to_clip",
    "add_video_effect_to_clip": "kdenlive_gui_apply_effect_to_clip",
    "add_video_effect_to_timeline_clip": "kdenlive_gui_apply_effect_to_clip",
    "apply_color_correction_effect_to_clip": "kdenlive_gui_apply_effect_to_clip",
    "apply_color_effect_to_timeline_clip": "kdenlive_gui_apply_effect_to_clip",
    "trim_clip_boundaries": "kdenlive_gui_trim_clip_boundary",
    "split_clip_at_playhead": "kdenlive_gui_split_clip_at_playhead",
    "edit_timeline_guide": "kdenlive_gui_edit_guide_marker",
    "open_clip_properties_panel": "kdenlive_gui_open_clip_properties",
    "open_clip_property_section": "kdenlive_gui_open_clip_properties",
    "add_video_track": "kdenlive_gui_add_track",
}


def _probe_video(path: str) -> dict[str, Any]:
    meta: dict[str, Any] = {"introspection_source": "manifest"}
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,avg_frame_rate,duration",
        "-show_format",
        "-of",
        "json",
        path,
    ]
    try:
        result = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=15)
        data = json.loads(result.stdout or "{}")
        stream = (data.get("streams") or [{}])[0]
        fmt = data.get("format") or {}
        duration = stream.get("duration") or fmt.get("duration")
        meta.update(
            {
                "introspection_source": "ffprobe",
                "width": int(stream.get("width") or 0),
                "height": int(stream.get("height") or 0),
                "duration_seconds": round(float(duration), 3) if duration else 0.0,
                "frame_rate": str(stream.get("avg_frame_rate") or ""),
                "container_format": str(fmt.get("format_name") or ""),
            }
        )
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError) as exc:
        meta["probe_error"] = str(exc)
    return meta


def _seed_stem(seed: SeedRecord) -> str:
    return seed.seed_id


def _safe_source_name(seed: SeedRecord) -> str:
    fmt = (seed.format or Path(seed.local_path).suffix.lstrip(".") or "webm").lower()
    return f"{seed.seed_id}.{fmt}"


def _project_doc(seed: SeedRecord, paths: dict[str, str]) -> dict[str, Any]:
    width = int(seed.metadata.get("width") or 1920)
    height = int(seed.metadata.get("height") or 1080)
    duration = float(seed.metadata.get("duration_seconds") or 10.0)
    profile_name = "hd1080p30"
    if width >= 3000:
        profile_name = "4k30"
    elif width <= 1280 and height <= 720:
        profile_name = "hd720p30"
    return {
        "version": "1.0",
        "name": _seed_stem(seed),
        "profile": {
            "name": profile_name,
            "width": width,
            "height": height,
            "fps_num": 30,
            "fps_den": 1,
            "progressive": True,
            "dar_num": 16,
            "dar_den": 9,
        },
        "bin": [
            {
                "id": "clip0",
                "name": _seed_stem(seed),
                "source": paths["source_vm_path"],
                "duration": duration,
                "type": "video",
            }
        ],
        "tracks": [
            {
                "id": 0,
                "name": "V1",
                "type": "video",
                "mute": False,
                "hide": False,
                "locked": False,
                "clips": [
                    {
                        "clip_id": "clip0",
                        "in": 0.0,
                        "out": duration,
                        "position": 0.0,
                        "filters": [],
                    }
                ],
            }
        ],
        "transitions": [],
        "guides": [],
        "metadata": {
            "software": "kdenlive-cli 1.0",
            "seed_id": seed.seed_id,
            "source_summary": seed.metadata.get("content_summary", ""),
        },
    }


def _xml_escape(value: Any) -> str:
    text = str(value)
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _seconds_to_frames(seconds: float, fps_num: int = 30, fps_den: int = 1) -> int:
    return int(round(float(seconds) * (fps_num / max(fps_den, 1))))


def _project_duration(project: dict[str, Any]) -> float:
    duration = 0.0
    for clip in project.get("bin", []):
        duration = max(duration, float(clip.get("duration") or 0.0))
    for track in project.get("tracks", []):
        for clip in track.get("clips", []):
            clip_duration = max(float(clip.get("out") or 0.0) - float(clip.get("in") or 0.0), 0.0)
            duration = max(duration, float(clip.get("position") or 0.0) + clip_duration)
    return duration or 1.0


def _clip_type_num(clip_type: str) -> int:
    return {
        "video": 0,
        "audio": 1,
        "image": 2,
        "color": 3,
        "title": 4,
    }.get(clip_type, 0)


def _clip_mlt_service(clip_type: str) -> str:
    return {
        "video": "avformat-novalidate",
        "audio": "avformat-novalidate",
        "image": "qimage",
        "color": "color",
        "title": "kdenlivetitle",
    }.get(clip_type, "avformat-novalidate")


def _title_xmldata(clip: Dict[str, Any], width: int, height: int) -> str:
    text = str(clip.get("title_text") or clip.get("name") or "Lower Third")
    font_size = max(22, int(height * 0.07))
    box_h = max(font_size + 18, int(height * 0.14))
    box_w = max(1, width - 80)
    box_y = max(0, height - box_h - 30)
    text_y = box_y + max(6, int((box_h - font_size) / 2) - 2)
    return (
        f'<kdenlivetitle width="{width}" height="{height}" LC_NUMERIC="C">'
        '<item type="QGraphicsRectItem" z-index="0">'
        f'<position x="30" y="{box_y}">'
        '<transform>1,0,0,0,1,0,0,0,1</transform>'
        '</position>'
        f'<content rect="0,0,{width - 60},{box_h}" pencolor="0,0,0,0" penwidth="0" brushcolor="0,0,0,150"/>'
        '</item>'
        '<item type="QGraphicsTextItem" z-index="1">'
        f'<position x="40" y="{text_y}">'
        '<transform>1,0,0,0,1,0,0,0,1</transform>'
        '</position>'
        f'<content font="DejaVu Sans" font-weight="75" font-pixel-size="{font_size}" '
        'font-italic="0" font-underline="0" letter-spacing="0" '
        'font-color="255,255,255,255" font-outline="2" font-outline-color="0,0,0,220" '
        f'box-width="{box_w}" box-height="{box_h}" alignment="1" shadow="0;0;0;0;0">{_xml_escape(text)}</content>'
        '</item>'
        '<background color="0,0,0,0"/>'
        '</kdenlivetitle>'
    )


def _docproperties(project: dict[str, Any], duration_frames: int) -> dict[str, Any]:
    metadata = project.get("metadata", {})
    profile = project.get("profile", {})
    return {
        "version": "1.04",
        "profile": profile.get("name", "custom"),
        "documentid": metadata.get("documentid") or str(uuid.uuid4()),
        "position": 0,
        "zonein": 0,
        "zoneout": max(duration_frames - 1, 0),
        "activeTrack": max(len(project.get("tracks", [])) - 1, 0),
        "audioChannels": 2,
        "enableproxy": 0,
        "generateproxy": 0,
        "generateimageproxy": 0,
        "proxyextension": "mp4",
        "previewextension": "mp4",
        "zoom": 8,
        "verticalzoom": 1,
    }


def _project_xml(project: dict[str, Any]) -> str:
    profile = project.get("profile", {})
    width = int(profile.get("width") or 1920)
    height = int(profile.get("height") or 1080)
    fps_num = int(profile.get("fps_num") or 30)
    fps_den = int(profile.get("fps_den") or 1)
    dar_num = int(profile.get("dar_num") or 16)
    dar_den = int(profile.get("dar_den") or 9)
    sar_num = dar_num * height
    sar_den = dar_den * width
    max_duration_frames = max(_seconds_to_frames(_project_duration(project), fps_num, fps_den), 1)

    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        "<!-- cli-anything-project-json:"
        f"{base64.b64encode(json.dumps(project, ensure_ascii=False, sort_keys=True, default=str).encode('utf-8')).decode('ascii')} -->",
        '<mlt LC_NUMERIC="C" version="7.0.0" '
        f'title="{_xml_escape(project.get("name", "untitled"))}" producer="maintractor">',
        f'  <profile description="{_xml_escape(profile.get("name", "custom"))}" '
        f'width="{width}" height="{height}" progressive="{1 if profile.get("progressive", True) else 0}" '
        f'sample_aspect_num="{sar_num}" sample_aspect_den="{sar_den}" '
        f'display_aspect_num="{dar_num}" display_aspect_den="{dar_den}" '
        f'frame_rate_num="{fps_num}" frame_rate_den="{fps_den}" colorspace="709"/>',
        f'  <producer id="black" in="0" out="{max(max_duration_frames - 1, 0)}">',
        f'    <property name="length">{max_duration_frames}</property>',
        '    <property name="eof">pause</property>',
        '    <property name="resource">black</property>',
        '    <property name="aspect_ratio">1</property>',
        '    <property name="mlt_service">color</property>',
        '    <property name="mlt_image_format">rgba</property>',
        '    <property name="set.test_audio">0</property>',
        "  </producer>",
    ]
    for clip in project.get("bin", []):
        duration_frames = _seconds_to_frames(float(clip.get("duration") or 0.0), fps_num, fps_den)
        clip_type = str(clip.get("type", "video"))
        type_attr = ' type="6"' if clip_type == "title" else ""
        lines.extend(
            [
                f'  <producer id="{_xml_escape(clip.get("id", ""))}"{type_attr} in="0" out="{max(duration_frames - 1, 0)}">',
                f'    <property name="length">{duration_frames}</property>',
                '    <property name="eof">pause</property>',
                f'    <property name="resource">{_xml_escape(clip.get("source", ""))}</property>',
                f'    <property name="mlt_service">{_xml_escape(_clip_mlt_service(clip_type))}</property>',
                '    <property name="seekable">1</property>',
            ]
        )
        if clip_type == "title":
            lines.extend(
                [
                    '    <property name="audio_index">-1</property>',
                    '    <property name="video_index">0</property>',
                    '    <property name="set.test_audio">0</property>',
                    f'    <property name="xmldata">{_xml_escape(_title_xmldata(clip, width, height))}</property>',
                ]
            )
        else:
            lines.extend(['    <property name="audio_index">1</property>', '    <property name="video_index">0</property>'])
        lines.extend(
            [
                f'    <property name="kdenlive:clipname">{_xml_escape(clip.get("name", ""))}</property>',
                f'    <property name="kdenlive:clip_type">{_clip_type_num(clip_type)}</property>',
                '    <property name="kdenlive:folderid">-1</property>',
                f'    <property name="kdenlive:id">{_xml_escape(clip.get("id", ""))}</property>',
                "  </producer>",
            ]
        )
    lines.append('  <playlist id="main_bin">')
    lines.append('    <property name="xml_retain">1</property>')
    for name, value in _docproperties(project, max_duration_frames).items():
        lines.append(f'    <property name="kdenlive:docproperties.{_xml_escape(name)}">{_xml_escape(value)}</property>')
    for clip in project.get("bin", []):
        clip_id = _xml_escape(clip.get("id", ""))
        lines.append(f'    <entry in="0" out="0" producer="{clip_id}"/>')
    lines.append("  </playlist>")
    for track in project.get("tracks", []):
        lines.append(f'  <playlist id="playlist{int(track.get("id", 0))}">')
        lines.append(f'    <property name="kdenlive:track_name">{_xml_escape(track.get("name", ""))}</property>')
        lines.append(f'    <property name="kdenlive:trackheight">{track.get("height", 70)}</property>')
        if track.get("type", "video") == "audio":
            lines.append('    <property name="kdenlive:audio_track">1</property>')
        prev_end = 0.0
        for clip_entry in track.get("clips", []):
            pos = float(clip_entry.get("position") or 0.0)
            gap = pos - prev_end
            if gap > 0.001:
                lines.append(f'    <blank length="{_seconds_to_frames(gap, fps_num, fps_den)}"/>')
            in_frames = _seconds_to_frames(float(clip_entry.get("in") or 0.0), fps_num, fps_den)
            out_frames = _seconds_to_frames(float(clip_entry.get("out") or 0.0), fps_num, fps_den)
            lines.append(
                f'    <entry producer="{_xml_escape(clip_entry.get("clip_id", ""))}" '
                f'in="{in_frames}" out="{max(out_frames - 1, 0)}"/>'
            )
            prev_end = pos + max(float(clip_entry.get("out") or 0.0) - float(clip_entry.get("in") or 0.0), 0.0)
        lines.append("  </playlist>")
    lines.append(f'  <tractor id="maintractor" in="0" out="{max(max_duration_frames - 1, 0)}">')
    lines.append('    <property name="kdenlive:projectTractor">1</property>')
    lines.append('    <property name="kdenlive:trackheight">70</property>')
    for track in project.get("tracks", []):
        lines.append(f'    <track producer="playlist{int(track.get("id", 0))}"/>')
    lines.extend(["  </tractor>", "</mlt>"])
    return "\n".join(lines)


@register_adapter
class KdenliveAdapter(AppAdapter):
    """Adapter for Kdenlive, backed by a real .kdenlive project file."""

    name = "kdenlive"
    supported_formats = ["webm", "mp4", "mov", "mkv"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        meta = _probe_video(seed.local_path)
        for key, value in seed.metadata.items():
            if key not in meta:
                meta[key] = value
        stem = _seed_stem(seed)
        meta.setdefault("prepared_cli_project_path", f"/home/user/Documents/{stem}.kdenlive")
        meta.setdefault("required_result_vm_path", f"/home/user/Documents/{stem}_result.kdenlive")
        meta.setdefault("forbidden_output_paths", ["/home/user/Documents/result.kdenlive"])
        (output_dir / f"{seed.seed_id}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return meta

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        name = _safe_source_name(seed)
        stem = _seed_stem(seed)
        return {
            "source_vm_path": f"/home/user/Documents/{name}",
            "project_vm_path": f"/home/user/Documents/{stem}.kdenlive",
            "launch_vm_path": f"/home/user/Documents/{name}",
            "result_vm_path": f"/home/user/Documents/{stem}_result.kdenlive",
        }

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        vm.shell("mkdir -p /home/user/Documents", wait=0)
        if not vm.upload_file(seed.local_path, paths["source_vm_path"]):
            raise RuntimeError(f"Failed to upload seed to VM: {seed.local_path}")

        project_xml = _project_xml(_project_doc(seed, paths))
        quoted_project = shlex.quote(paths["project_vm_path"])
        encoded_project = base64.b64encode(project_xml.encode("utf-8")).decode("ascii")
        temp_project = f"{paths['project_vm_path']}.tmp"
        write_result = vm.shell(
            f"printf %s {shlex.quote(encoded_project)} | base64 -d > {shlex.quote(temp_project)} && "
            f"test -s {shlex.quote(temp_project)} && mv {shlex.quote(temp_project)} {quoted_project} && "
            f"test -s {quoted_project}",
            wait=0.5,
        )
        if not write_result.get("ok"):
            raise RuntimeError(
                "Failed to write prepared Kdenlive project: "
                f"{write_result.get('stderr', '')[:500]}"
            )
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        return (
            "DISPLAY=:0 bash -lc "
            + shlex.quote(
                "if command -v kdenlive >/dev/null 2>&1; then "
                f"kdenlive {shlex.quote(vm_paths['project_vm_path'])} >/tmp/kdenlive.log 2>&1 & "
                "fi"
            )
        )

    def _default_app_launch_command(self, paths: dict[str, str]) -> list[str]:
        return ["kdenlive", paths["project_vm_path"]]

    def build_kill_cmd(self) -> str:
        return "pkill -9 -f 'kdenlive|melt' || true"

    def get_app_launch_wait(self) -> float:
        return 20.0

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        hints = seed.metadata.get("task_hints") or seed.metadata.get("agent_task_hints") or []
        hint_text = "; ".join(str(h) for h in hints[:4]) if isinstance(hints, list) else str(hints)
        return (
            f"Explore this Kdenlive video seed: {seed.seed_id}. The source video is at "
            f"{vm_paths['source_vm_path']}; the prepared Kdenlive project is "
            f"{vm_paths['project_vm_path']}; export scored results to {vm_paths['result_vm_path']}. "
            "Focus on reliable video-editing operations that can be represented in Kdenlive XML: "
            "timeline trim/split/move, filters/effects, guides, transitions, and XML export. "
            "The GUI opens the same project file that CLI commands edit; if the GUI view looks stale after CLI edits, "
            "use CLI inspection/export as the source of truth. "
            f"Seed-specific hints: {hint_text or 'inspect the video metadata and timeline'}."
        )

    def get_app_description(self) -> str:
        return (
            "Kdenlive is a non-linear video editor used to assemble clips on tracks, trim "
            "in/out points, split and move timeline segments, add transitions, apply video "
            "effects such as brightness, contrast, saturation, blur, fade, speed, crop, and "
            "rotate, add guides/markers, preview timing in the project monitor, edit titles, "
            "and export project files or rendered media. In this pipeline, the GUI opens the "
            "prepared .kdenlive file while /home/user/.local/bin/cli-anything-kdenlive can "
            "make file-level edits to that same project file. Strong tasks may combine CLI "
            "precision with GUI visual inspection or fine-tuning."
        )

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        return [
            {
                "name": "kdenlive_media_timeline",
                "prompt": (
                    "Goal: inspect the seed video and the prepared timeline. Prioritize project "
                    "info, bin list/get, timeline list, source duration, track layout, and obvious "
                    "main-action trim points."
                ),
            },
            {
                "name": "kdenlive_edits",
                "prompt": (
                    "Goal: explore reliable timeline edits: trim, split, move, add filters, add "
                    "guides, and add transitions. Target tool families: kdenlive_timeline_*, "
                    "kdenlive_filter_*, kdenlive_guide_*, kdenlive_transition_*."
                ),
            },
            {
                "name": "kdenlive_export",
                "prompt": (
                    "Goal: export the edited project to the requested result `.kdenlive` path "
                    "and verify the XML exists. "
                    "Target tool: kdenlive_export_xml."
                ),
            },
        ]

    def get_synthesis_prompt(self) -> str:
        return KDENLIVE_SYNTHESIS_PROMPT

    def get_cli_registry(self) -> list[dict[str, Any]]:
        from task_weave.synthesis.cli_tools import load_cli_registry

        return load_cli_registry("kdenlive")

    def get_gui_whitelist(self) -> list[dict[str, Any]]:
        return [dict(tool) for tool in KDENLIVE_GUI_TOOLS]

    def canonicalize_tool_name(self, name: str) -> str:
        return KDENLIVE_GUI_ALIAS_MAP.get(name, name)

    def finalize_tool_pool(self, tool_pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
        finalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        gui_by_name = {tool["name"]: tool for tool in KDENLIVE_GUI_TOOLS}

        for tool in tool_pool:
            normalized = self.normalize_tool_candidate(tool)
            name = str(normalized.get("name", "") or "")
            if not name:
                continue
            if name in seen:
                # Preserve CLI entries over GUI duplicates; otherwise keep first.
                if normalized.get("usage"):
                    for idx, existing in enumerate(finalized):
                        if existing.get("name") == name and not existing.get("usage"):
                            finalized[idx] = normalized
                            break
                continue
            if name in gui_by_name and not normalized.get("usage"):
                # Use the curated description, but keep provenance from exploration.
                merged_from = list(normalized.get("merged_from", []) or [])
                aliases = list(normalized.get("aliases", []) or [])
                normalized = {
                    **gui_by_name[name],
                    "merged_from": merged_from or [name],
                    "mode": "gui",
                    **({"aliases": aliases} if aliases else {}),
                }
            elif not normalized.get("usage"):
                normalized.setdefault("mode", "gui")
            finalized.append(normalized)
            seen.add(name)

        for gui_tool in KDENLIVE_GUI_TOOLS:
            if gui_tool["name"] not in seen:
                finalized.append({
                    "name": gui_tool["name"],
                    "description": gui_tool["description"],
                    "merged_from": [gui_tool["name"]],
                    "mode": "gui",
                })
                seen.add(gui_tool["name"])

        return finalized

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **Kdenlive CLI/GUI sync:**\n"
            "  CLI commands update the `.kdenlive` file on disk, but the already-open\n"
            "  Kdenlive timeline may not refresh automatically. If you switch from CLI\n"
            "  back to GUI for visual inspection or GUI-only edits, reload/reopen the\n"
            "  current project or the exported result before relying on the screenshot.\n"
            "  Use CLI inspection commands to confirm file-level edits when the GUI view\n"
            "  looks stale."
        )

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return KDENLIVE_TOOL_SEMANTIC_TOKENS

    def get_procedural_tokens(self) -> tuple[str, ...]:
        return ("step 1", "step 2", "first,", "then,", "next,", "finally,", "click ")

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        return ("playhead", "current selection", "preview frame", "zoom level")

    def validate_export_task(self, pkg: dict[str, Any]) -> list[str]:
        result_vm_path = str(pkg.get("result_vm_path", "") or "")
        if not result_vm_path.endswith(".kdenlive"):
            return [
                "kdenlive tasks must set result_vm_path to an exported .kdenlive XML "
                f"under /home/user/Documents/, got {result_vm_path!r}"
            ]
        if not result_vm_path.startswith("/home/user/Documents/"):
            return [f"kdenlive result_vm_path must be under /home/user/Documents/, got {result_vm_path!r}"]
        return []
