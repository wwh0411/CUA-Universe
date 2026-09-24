"""VLC application adapter for file-based synthesis."""

from __future__ import annotations

import json
import shlex
import wave
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.seed_manifest import SeedRecord


VLC_SYNTHESIS_PROMPT = """\
You are designing a file-based desktop GUI benchmark task for VLC media player.

You are given:
- a specific seed media file that is already placed under /home/user/Documents/
- screenshots from exploring this seed in VLC
- a tool chain that the task should naturally require

Your job is to generate ONE complete task package as JSON.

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

Requirements:
1. The task must be grounded in this exact VLC seed media file and its metadata.
2. The instruction must read like a natural user request describing the desired final outcome, not click-by-click steps. Put operational hints in `task_guidance`.
3. The task must plausibly require the given tool chain. Every CLI or GUI tool in the chain should correspond to a necessary part of the requested result.
3a. VLC tasks in this adapter must be mixed GUI+CLI tasks. Each generated task must require at least one file-producing native VLC CLI command such as `vlc_convert_audio_wav` and at least one concrete GUI operation such as Playback > Loop, View > Playlist, Tools > Audio Effects, or Audio menu settings. Do not produce CLI-only conversion tasks.
3b. `vlc_open_media_file` and `vlc_app_open` are native CLI commands that open the GUI, but they do not count as the required GUI operation by themselves. The GUI part must be a real menu/dialog/control interaction.
3c. Do not add extra VLC preference/configuration goals unless the tool chain explicitly contains a preference or audio-effects tool for that setting. For example, do not ask for maximum volume, hotkeys, recording folders, or advanced preferences when the chain is only conversion + open media + loop/playlist review.
4. Prefer reliable VLC tasks with persistent or objectively checkable outcomes:
   - change VLC preferences stored in `/home/user/.config/vlc/vlcrc`
   - set recording/snapshot/output directories
   - configure max volume, fullscreen behavior, minimal interface, one-instance behavior, global play/pause hotkey, repeat/loop, or playback defaults
   - extract or convert audio/video to a named file under `/home/user/Documents/` or `/home/user/Desktop/`; prefer WAV output for audio conversion when the task does not specifically require MP3, because the verifier can inspect WAV headers reliably
   - save a frame/snapshot from a video seed to a named image file
   - open/play a specific local seed or URL only if the verifier can check VLC status or a persistent side effect
5. Do NOT make success depend only on transient UI state such as current playback position, active playlist selection, cursor location, hover state, or a temporary dialog remaining open.
6. For real-audio seeds, prefer audio-focused tasks: play the music/effect, convert it to WAV or MP3, adjust VLC audio settings, make a short repeat/loop preference task, or set volume-related preferences. Prefer `vlc_convert_audio_wav` unless the requested final artifact must be MP3. Do not ask for visual video operations on audio-only seeds.
7. For video seeds, prefer visual playback, fullscreen, aspect ratio/crop, snapshot, wallpaper-frame, or video conversion tasks. Do not ask for audio-only waveform edits; VLC is a player/converter, not an audio editor.
8. The setup must stay light: place the seed media file and launch VLC on that file.
9. The evaluator must be a Python verifier with entrypoint `verify`.
10. The verifier should inspect persistent state:
    - VLC config text at `/home/user/.config/vlc/vlcrc`
    - existence, name, size, extension, and simple headers of exported files
    - audio WAV headers with Python stdlib `wave`
    - image/video file existence and non-empty size
    - OSWorld VLC getters if the generated task package explicitly uses existing VLC result types
11. The unchanged seed should score 0.0, or below 0.1 if a small missing-file guard is needed.
12. If `task_guidance` includes a CLI command, it must match one of the listed VLC CLI usage patterns. Do not invent `vlc --command`, `vlc --set-pref`, or non-native wrapper tools.
13. CLI commands that directly open VLC affect the GUI. CLI commands that write files, such as conversion or scene snapshot, create separate output artifacts on disk; after such commands, the agent should inspect the output file and then open the output file in VLC or use a concrete VLC GUI menu/dialog/control required by the task. Do not tell the agent to use File > Revert; VLC is not editing a working document that needs reverting.
14. `result_vm_path` should point to the persistent artifact being scored:
    - `/home/user/.config/vlc/vlcrc` for preference tasks
    - the named output file for conversion/snapshot tasks
    - `/home/user/Documents/<seed_filename>` only for tasks verified by VLC status/getters

Return ONLY one JSON block in this shape:
```json
{
  "instruction": "natural language task starting from an already-open VLC seed",
  "why_this_task_fits_this_seed": "one concise sentence",
  "seed_id": "seed identifier",
  "seed_resource": {
    "local_path": "resources/<seed media file>",
    "vm_path": "/home/user/Documents/<seed media file>",
    "launch_vm_path": "/home/user/Documents/<seed media file>",
    "format": "wav"
  },
  "light_setup_spec": {
    "files_to_place": [
      {
        "resource_path": "resources/<seed media file>",
        "path": "/home/user/Documents/<seed media file>"
      }
    ],
    "app_launch": {
      "command": ["sh", "-lc", "VLC_VERBOSE=-1 vlc --no-video-title-show /home/user/Documents/<seed media file>"],
      "window_title": "VLC media player"
    }
  },
  "evaluator": {
    "kind": "python_verifier",
    "entrypoint": "verify"
  },
  "verifier_code": "import os\\n\\ndef verify(result, expected, **kwargs) -> float:\\n    return 0.0",
  "task_guidance": "short guidance: VLC is open on the seed; use native VLC CLI only for listed open/convert/snapshot actions and visually confirm GUI or output files",
  "result_vm_path": "/home/user/.config/vlc/vlcrc",
  "expected": {
    "type": "rule",
    "rules": {}
  },
  "snapshot": "desktop",
  "source": "file_based_synthesis",
  "related_apps": ["vlc"]
}
```
"""


VLC_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "vlc_app_open": ("open", "launch", "vlc", "preferences", "settings"),
    "vlc_app_help": ("help", "supported", "option", "command"),
    "vlc_open_media_file": ("open", "play", "media", "file"),
    "vlc_open_media_at_time": ("start", "time", "seek", "resume", "scene"),
    "vlc_play_fullscreen": ("fullscreen", "full screen", "fill", "screen"),
    "vlc_play_paused_segment": ("pause", "segment", "frame", "scene", "start", "stop"),
    "vlc_open_network_stream": ("stream", "url", "network", "link"),
    "vlc_snapshot_frame": ("snapshot", "frame", "image", "png", "save"),
    "vlc_convert_audio_mp3": ("convert", "mp3", "audio", "extract", "song"),
    "vlc_convert_audio_wav": ("convert", "wav", "audio", "extract", "wave"),
    "vlc_convert_video_mp4": ("convert", "mp4", "video", "save", "transcode"),
    "vlc_open_preferences_file": ("preferences", "settings", "config", "vlcrc"),
    "vlc_reset_user_config": ("reset", "defaults", "config"),
    "gui_menus": ("menu", "preferences", "settings", "tools", "media", "playback"),
    "gui_tools": ("control", "play", "pause", "volume", "playlist", "fullscreen"),
}


VLC_REAL_GUI_TOOL_NAMES = {
    "open_audio_effects_panel",
    "adjust_audio_effects",
    "toggle_playback_loop",
    "toggle_playlist_panel",
    "adjust_audio_settings",
    "open_convert_save_dialog",
    "configure_gui_media_conversion",
    "apply_audio_equalizer_preset",
    "toggle_audio_effects_module",
    "configure_audio_effect",
    "configure_audio_equalizer",
}

VLC_FILE_CLI_TOOL_NAMES = {
    "vlc_convert_audio_mp3",
    "vlc_convert_audio_wav",
    "vlc_convert_video_mp4",
    "vlc_snapshot_frame",
}

VLC_CORE_CLI_TOOL_NAMES = {
    "vlc_open_media_file",
    "vlc_convert_audio_wav",
    "vlc_convert_audio_mp3",
    "vlc_app_open",
    "vlc_open_preferences_file",
}

VLC_GUI_TOOLS: list[dict[str, Any]] = [
    {
        "name": "open_audio_effects_panel",
        "description": (
            "Use the VLC GUI Tools menu to open Audio Effects, exposing the Equalizer, "
            "Compressor, Spatializer, and related audio-effect tabs for the currently loaded media."
        ),
    },
    {
        "name": "adjust_audio_effects",
        "description": (
            "Use VLC's GUI Audio Effects dialog to enable or adjust an equalizer/effect setting, "
            "then close the dialog so VLC persists the setting in its user configuration when applicable."
        ),
    },
    {
        "name": "toggle_playback_loop",
        "description": (
            "Use the VLC GUI Playback menu or loop control to toggle repeat/loop mode for the "
            "currently loaded playlist item so the media can be reviewed repeatedly."
        ),
    },
    {
        "name": "toggle_playlist_panel",
        "description": (
            "Use the VLC GUI View menu to show or hide the Playlist panel and confirm which "
            "local media or converted output is loaded."
        ),
    },
    {
        "name": "adjust_audio_settings",
        "description": (
            "Use VLC's GUI Audio menu or visible volume controls to change audio-related playback "
            "settings for the loaded media."
        ),
    },
    {
        "name": "open_convert_save_dialog",
        "description": (
            "Use VLC's GUI Media menu to open Convert/Save for the currently loaded media, "
            "confirm the source media is available, and proceed to the conversion settings dialog."
        ),
    },
    {
        "name": "configure_gui_media_conversion",
        "description": (
            "Use VLC's GUI Convert/Save workflow to select a conversion profile, choose a destination "
            "path, and start a media conversion through the visible dialog."
        ),
    },
]


def _probe_wav(path: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    try:
        with wave.open(str(path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            meta.update(
                {
                    "sample_rate_hz": rate,
                    "channels": wf.getnchannels(),
                    "sample_width_bits": wf.getsampwidth() * 8,
                    "frame_count": frames,
                    "duration_seconds": round(frames / rate, 3) if rate else 0.0,
                    "audio_format": f"PCM {wf.getsampwidth() * 8}-bit WAV",
                }
            )
    except (wave.Error, EOFError, OSError) as exc:
        meta["wav_probe_error"] = str(exc)
    return meta


def _probe_video(path: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    try:
        import cv2  # type: ignore
    except Exception as exc:
        return {"video_probe_error": f"cv2 unavailable: {exc}"}
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            return {"video_probe_error": "cv2 could not open media"}
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        meta.update(
            {
                "frame_count": frames,
                "fps": round(fps, 3),
                "width": width,
                "height": height,
                "duration_seconds": round(frames / fps, 3) if frames and fps else 0.0,
                "orientation": "portrait" if height > width else "landscape",
            }
        )
    finally:
        cap.release()
    return meta


@register_adapter
class VLCAdapter(AppAdapter):
    """Adapter for VLC media playback, settings, snapshot, and conversion tasks."""

    name = "vlc"
    supported_formats = ["avi", "wav", "webm", "mp3", "ogg", "mp4", "mkv", "flac"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        path = Path(seed.local_path)
        fmt = seed.format.lower()
        meta: dict[str, Any] = {
            "introspection_source": "vlc_media_probe",
            "seed_filename": path.name,
            "format": fmt,
            "file_size": path.stat().st_size if path.exists() else seed.file_size,
            "media_kind": self._media_kind(fmt),
            "seed_role": seed.metadata.get("seed_role", ""),
            "agent_text": seed.metadata.get("agent_text") or seed.metadata.get("description", ""),
            "vlc_task_uses": seed.metadata.get("vlc_task_uses", []),
            "suggested_task_focus": seed.metadata.get("suggested_task_focus", seed.metadata.get("vlc_task_uses", [])),
        }
        if fmt == "wav" and path.exists():
            meta.update(_probe_wav(path))
        elif fmt in {"avi", "webm", "mp4", "mkv"} and path.exists():
            meta.update(_probe_video(path))
        for key in (
            "description",
            "original_filename",
            "osworld_reference_tasks",
            "tags",
        ):
            if key in seed.metadata:
                meta[key] = seed.metadata[key]
        out_path = output_dir / f"{seed.seed_id}.json"
        out_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        return meta

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        media_name = Path(seed.local_path).name
        media_path = f"/home/user/Documents/{media_name}"
        return {
            "source_vm_path": media_path,
            "launch_vm_path": media_path,
            "media_vm_path": media_path,
            "config_vm_path": "/home/user/.config/vlc/vlcrc",
        }

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        vm.shell("mkdir -p /home/user/Documents /home/user/Desktop /home/user/.config/vlc", wait=1.0)
        ok = vm.upload_file(seed.local_path, paths["source_vm_path"])
        if not ok:
            raise RuntimeError(f"Failed to upload VLC seed media: {seed.local_path}")
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        media_path = shlex.quote(vm_paths["launch_vm_path"])
        return f"DISPLAY=:0 VLC_VERBOSE=-1 vlc --no-video-title-show {media_path} >/tmp/vlc.log 2>&1 &"

    def build_kill_cmd(self) -> str:
        return "pkill -x vlc 2>/dev/null; pkill -x cvlc 2>/dev/null; true"

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        kind = self._media_kind(seed.format)
        description = seed.metadata.get("agent_text") or seed.metadata.get("description") or Path(seed.local_path).name
        uses = seed.metadata.get("suggested_task_focus") or seed.metadata.get("vlc_task_uses") or []
        focus = ", ".join(str(x) for x in uses) if uses else "playback controls, preferences, conversion, and output files"
        return (
            f"Explore VLC with this {kind} seed at {vm_paths['launch_vm_path']}.\n"
            f"Seed summary: {description}\n"
            f"Focus on workflows this seed supports: {focus}. "
            "Inspect Media, Playback, Audio/Video, Tools > Preferences, playlist controls, repeat/loop, "
            "fullscreen, snapshot/recording output, and any conversion/export workflow. "
            "For audio-only seeds, prioritize playback, playlist, volume, audio effects, repeat, and conversion; "
            "do not force visual-video tasks onto audio seeds."
        )

    def get_app_description(self) -> str:
        return (
            "VLC media player is a desktop media player and lightweight converter. It can open local "
            "audio/video files and network streams, control playback, seek to timestamps, toggle fullscreen, "
            "manage playlists, adjust audio/video effects, save snapshots from video, record or convert media, "
            "and persist preferences in the user's VLC config file. Native `vlc` and `cvlc` CLI commands can "
            "open media in the GUI or perform file-producing conversion/snapshot actions. Robust tasks should "
            "verify persistent files or config values, because playback position and visible controls are transient."
        )

    def get_app_launch_wait(self) -> float:
        return 8.0

    def get_readiness_command(self) -> str | None:
        return "pgrep -f 'vlc' >/dev/null && echo available"

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        return [
            {
                "name": "vlc_media_playback_controls",
                "prompt": (
                    "Goal: explore VLC playback controls and visible media state. Prioritize open/play/pause, "
                    "seek, playlist, repeat/loop, volume, fullscreen, and media information."
                ),
            },
            {
                "name": "vlc_preferences_and_persistence",
                "prompt": (
                    "Goal: explore persistent VLC settings under Tools > Preferences. Prioritize max volume, "
                    "recording/snapshot folder, minimal interface, fullscreen behavior, one-instance behavior, "
                    "global hotkeys, and settings that write to vlcrc."
                ),
            },
            {
                "name": "vlc_conversion_and_outputs",
                "prompt": (
                    "Goal: explore reliable output-producing workflows. Prioritize Media > Convert/Save, "
                    "snapshot/recording, output filename/location, and CLI tools that create MP3/MP4/PNG artifacts."
                ),
            },
        ]

    def get_cli_registry(self) -> list[dict[str, Any]]:
        cli_path = Path(__file__).resolve().parent.parent.parent / "tool_definitions" / "vlc-cli.json"
        if not cli_path.exists():
            return []
        data = json.loads(cli_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []

    def get_gui_whitelist(self) -> list[dict[str, Any]]:
        return [
            {
                "name": tool["name"],
                "description": tool["description"],
                "match": tool["name"].split("_") + ["vlc", "audio", "playback", "playlist"],
            }
            for tool in VLC_GUI_TOOLS
        ]

    def finalize_tool_pool(self, tool_pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
        finalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        gui_defaults = {tool["name"]: tool for tool in VLC_GUI_TOOLS}
        for tool in tool_pool:
            updated = dict(tool)
            name = str(updated.get("name", "") or "")
            if not name or name in seen:
                continue
            if name in gui_defaults:
                updated.setdefault("description", gui_defaults[name]["description"])
                updated["mode"] = "gui"
                updated.pop("usage", None)
            elif name.startswith("vlc_"):
                updated["mode"] = "cli" if updated.get("usage") else updated.get("mode", "gui")
            finalized.append(updated)
            seen.add(name)

        for tool in VLC_GUI_TOOLS:
            if tool["name"] not in seen:
                enriched = dict(tool)
                enriched["mode"] = "gui"
                enriched["merged_from"] = [tool["name"]]
                finalized.append(enriched)
                seen.add(tool["name"])

        registry_by_name = {str(tool.get("name", "") or ""): tool for tool in self.get_cli_registry()}
        for name in sorted(VLC_CORE_CLI_TOOL_NAMES):
            if name in seen:
                continue
            tool = registry_by_name.get(name)
            if not tool:
                continue
            enriched = dict(tool)
            enriched["mode"] = "cli"
            enriched["merged_from"] = [name]
            finalized.append(enriched)
            seen.add(name)
        return finalized

    def get_seeded_trajectories(self, tool_pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_name = {str(tool.get("name", "") or ""): tool for tool in tool_pool}

        def project(name: str) -> dict[str, Any] | None:
            tool = by_name.get(name)
            if not tool:
                return None
            projected = {
                "name": name,
                "description": str(tool.get("description", "") or ""),
                "mode": str(tool.get("mode", "") or ("cli" if tool.get("usage") else "gui")),
            }
            if tool.get("usage"):
                projected["usage"] = tool["usage"]
            return projected

        seeded_specs = [
            (
                ["vlc_convert_audio_wav", "vlc_open_media_file", "toggle_playback_loop"],
                "Convert the real audio seed to a WAV artifact with native VLC CLI, open the converted file in VLC, and enable loop review through the GUI.",
            ),
            (
                ["vlc_convert_audio_wav", "vlc_open_media_file", "open_audio_effects_panel", "adjust_audio_effects"],
                "Convert the real audio seed to WAV with native VLC CLI, open the converted output, and adjust VLC audio effects through the GUI.",
            ),
            (
                ["vlc_convert_audio_wav", "vlc_open_media_file", "toggle_playlist_panel"],
                "Create a converted WAV artifact, open it in VLC, and use the GUI playlist panel to confirm the converted media is loaded.",
            ),
            (
                ["vlc_convert_audio_wav", "vlc_open_media_file", "adjust_audio_settings"],
                "Convert the seed to WAV, open the converted output in VLC, and use the GUI Audio menu or volume controls for audio review.",
            ),
            (
                ["vlc_convert_audio_mp3", "vlc_open_media_file", "toggle_playback_loop"],
                "Convert the real audio seed to MP3 with native VLC CLI, open the converted MP3, and enable repeat review through the GUI.",
            ),
            (
                ["vlc_convert_audio_mp3", "vlc_open_media_file", "toggle_playlist_panel"],
                "Create a converted MP3 artifact, open it in VLC, and use the GUI playlist panel to confirm the converted media is loaded.",
            ),
            (
                ["vlc_convert_audio_mp3", "vlc_open_media_file", "open_audio_effects_panel", "adjust_audio_effects"],
                "Convert the seed to MP3, open the converted output, and use VLC's Audio Effects dialog through the GUI.",
            ),
            (
                ["vlc_convert_audio_wav", "vlc_open_media_file", "toggle_playlist_panel", "toggle_playback_loop"],
                "Convert the seed to WAV, load the converted output, show the playlist panel, and enable GUI repeat review.",
            ),
            (
                ["vlc_convert_audio_wav", "vlc_open_media_file", "toggle_playback_loop", "adjust_audio_settings"],
                "Convert the seed to WAV, open it in VLC, enable repeat, and adjust an audio playback setting through the GUI.",
            ),
            (
                ["vlc_convert_audio_wav", "vlc_open_media_file", "toggle_playlist_panel", "open_audio_effects_panel"],
                "Convert the seed to WAV, open it, show the playlist panel, and open the Audio Effects dialog for review.",
            ),
            (
                ["vlc_convert_audio_wav", "vlc_open_media_file", "open_audio_effects_panel", "adjust_audio_effects", "toggle_playback_loop"],
                "Convert the seed to WAV, open the converted file, adjust audio effects, and enable repeat review in the VLC GUI.",
            ),
            (
                ["vlc_convert_audio_mp3", "vlc_open_media_file", "toggle_playback_loop", "adjust_audio_settings"],
                "Convert the seed to MP3, open it, enable repeat, and adjust audio playback through VLC's GUI controls.",
            ),
            (
                ["vlc_convert_audio_mp3", "vlc_open_media_file", "toggle_playlist_panel", "toggle_playback_loop"],
                "Convert the seed to MP3, open it, confirm it in the playlist panel, and enable repeat review.",
            ),
            (
                ["vlc_convert_audio_mp3", "vlc_open_media_file", "open_audio_effects_panel", "adjust_audio_effects", "toggle_playlist_panel"],
                "Convert the seed to MP3, open it, adjust audio effects, and use the playlist panel to confirm the loaded output.",
            ),
            (
                ["vlc_convert_audio_wav", "vlc_open_media_file", "adjust_audio_settings", "toggle_playlist_panel"],
                "Convert the seed to WAV, open it, adjust audio settings, and use the playlist panel to verify the loaded artifact.",
            ),
            (
                ["vlc_convert_audio_mp3", "vlc_open_media_file", "adjust_audio_settings", "toggle_playlist_panel"],
                "Convert the seed to MP3, open it, adjust audio settings, and use the playlist panel to verify the loaded artifact.",
            ),
            (
                ["vlc_convert_audio_wav", "vlc_open_media_file", "open_convert_save_dialog", "configure_gui_media_conversion"],
                "Convert the seed to WAV with native CLI, open the artifact, and inspect VLC's GUI Convert/Save workflow for comparison.",
            ),
            (
                ["vlc_convert_audio_mp3", "vlc_open_media_file", "open_convert_save_dialog", "configure_gui_media_conversion"],
                "Convert the seed to MP3 with native CLI, open the artifact, and use VLC's GUI Convert/Save dialog to review conversion settings.",
            ),
            (
                ["vlc_convert_audio_wav", "vlc_open_media_file", "open_convert_save_dialog", "toggle_playlist_panel"],
                "Convert the seed to WAV, open it, inspect the GUI Convert/Save dialog, and show the playlist panel for the loaded artifact.",
            ),
            (
                ["vlc_convert_audio_mp3", "vlc_open_media_file", "open_convert_save_dialog", "toggle_playback_loop"],
                "Convert the seed to MP3, open it, inspect GUI Convert/Save, and enable repeat playback for review.",
            ),
        ]
        trajectories: list[dict[str, Any]] = []
        for names, hint in seeded_specs:
            tools = [project(name) for name in names]
            if all(tools):
                trajectories.append({"tools": [tool for tool in tools if tool], "task_hint": hint})
        return trajectories

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **VLC CLI/GUI sync:**\n"
            "  `vlc ... <media>` opens or focuses a real VLC GUI window, so wait for the player window and "
            "visually confirm the media or URL is loaded. `cvlc` conversion and scene/snapshot commands write "
            "files on disk and do not update the already-open GUI; after using them, inspect the output file, "
            "open it in VLC or the file manager if needed, and make sure the named artifact exists. Preference "
            "Do not run registry labels such as `vlc_open_media_file` or `vlc_convert_audio_wav` as shell commands; "
            "run the raw command shown in the tool usage, for example `VLC_VERBOSE=-1 vlc --no-video-title-show \"<path>\"` "
            "or `cvlc -I dummy \"<input>\" --sout ... vlc://quit`. Preference "
            "changes made through the GUI are persisted in `/home/user/.config/vlc/vlcrc`; restart VLC when the "
            "setting only takes effect after relaunch."
        )

    def get_synthesis_prompt(self) -> str:
        return VLC_SYNTHESIS_PROMPT

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return VLC_TOOL_SEMANTIC_TOKENS

    def is_tool_chain_compatible_with_seed(self, seed: SeedRecord, chain: dict[str, Any]) -> bool:
        names = {
            str(tool.get("name", "") or "")
            for tool in chain.get("tools", [])
            if isinstance(tool, dict)
        }
        if not names:
            return False

        # Network-stream tasks are not grounded in a local seed file.
        if "vlc_open_network_stream" in names:
            return False

        kind = self._media_kind(seed.format)
        if kind == "audio":
            video_only = {
                "vlc_snapshot_frame",
                "vlc_convert_video_mp4",
                "vlc_play_fullscreen",
                "vlc_play_paused_segment",
            }
            if names.intersection(video_only):
                return False
            if not names.intersection(VLC_FILE_CLI_TOOL_NAMES):
                return False
            if not names.intersection(VLC_REAL_GUI_TOOL_NAMES):
                return False

            audio_seed_relevant = {
                "vlc_open_media_file",
                "vlc_open_media_at_time",
                "vlc_convert_audio_mp3",
                "vlc_convert_audio_wav",
                *VLC_REAL_GUI_TOOL_NAMES,
            }
            config_only = names.issubset(
                {
                    "vlc_app_open",
                    "vlc_app_help",
                    "vlc_open_preferences_file",
                    "vlc_reset_user_config",
                }
            )
            if config_only:
                return False
            return bool(names.intersection(audio_seed_relevant))

        return True

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        return (
            "current playback position",
            "current time",
            "active playlist selection",
            "hover controls",
            "mouse cursor",
            "temporary dialog",
        )

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        media_name = Path(seed.local_path).name
        spec: dict[str, Any] = {
            "files_to_place": [
                {
                    "resource_path": f"resources/{media_name}",
                    "path": paths["source_vm_path"],
                }
            ],
            "app_launch": {
                "pre_launch": [
                    "mkdir -p /home/user/Documents /home/user/Desktop /home/user/.config/vlc"
                ],
                "command": [
                    "sh",
                    "-lc",
                    f"VLC_VERBOSE=-1 vlc --no-video-title-show {shlex.quote(paths['launch_vm_path'])}",
                ],
                "window_title": "VLC media player",
            },
        }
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

    def build_seed_resource_spec(self, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        return {
            "local_path": f"resources/{Path(seed.local_path).name}",
            "vm_path": paths["source_vm_path"],
            "launch_vm_path": paths["launch_vm_path"],
            "format": seed.format,
        }

    def validate_export_task(self, pkg: dict[str, Any]) -> list[str]:
        result_path = str(pkg.get("result_vm_path") or "")
        if not result_path:
            return ["vlc tasks must set result_vm_path to a VLC config file, media output, snapshot, or seed path"]
        allowed_prefixes = ("/home/user/Documents/", "/home/user/Desktop/", "/home/user/.config/vlc/")
        if not result_path.startswith(allowed_prefixes):
            return [f"vlc result_vm_path must be under Documents, Desktop, or VLC config, got {result_path!r}"]
        return []

    @staticmethod
    def _media_kind(fmt: str) -> str:
        fmt = fmt.lower().lstrip(".")
        if fmt in {"wav", "mp3", "ogg", "flac", "aac", "m4a"}:
            return "audio"
        if fmt in {"avi", "webm", "mp4", "mkv", "mov"}:
            return "video"
        return "media"
