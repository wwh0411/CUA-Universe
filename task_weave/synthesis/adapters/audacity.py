"""Audacity application adapter for file-based synthesis.

Architecture (important — differs from every other adapter):

The agent drives a LIVE Audacity GUI through the ``cli-anything-audacity-live``
thin CLI, which sends scripting commands over Audacity's ``mod-script-pipe``
named pipe. Every CLI edit is applied to the real running Audacity process, so
changes are immediately visible in the GUI with **zero sync lag** — there is no
reload step (unlike draw.io). The verifiable artifact is the WAV the agent
exports from the live project, checked with Python's stdlib ``wave`` module.

Pipe enablement requires a one-time dance done in ``prepare_seed_on_vm``:
Audacity must run once to create ``audacity.cfg`` (which defaults the module to
``mod-script-pipe=4`` = "ask"), then the value is flipped to ``1`` = enabled,
then Audacity is relaunched (by ``build_launch_cmd``) with the module loaded so
the ``/tmp/audacity_script_pipe.{to,from}.<uid>`` FIFOs appear.
"""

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


# Real Audacity config inside the VM (created on first launch).
_AUDACITY_CFG = "/home/user/.audacity-data/audacity.cfg"
_CLI_BIN = "/home/user/.local/bin/cli-anything-audacity-live"


# ---------------------------------------------------------------------------
# WAV introspection (local, no VM)
# ---------------------------------------------------------------------------


def _probe_wav(path: str) -> dict[str, Any]:
    """Read a WAV header locally and return structural metadata."""
    meta: dict[str, Any] = {"introspection_source": "wave_header"}
    try:
        with wave.open(path, "r") as wf:
            channels = wf.getnchannels()
            rate = wf.getframerate()
            frames = wf.getnframes()
            width = wf.getsampwidth()
            meta.update(
                {
                    "channels": channels,
                    "sample_rate_hz": rate,
                    "sample_width_bits": width * 8,
                    "frame_count": frames,
                    "duration_seconds": round(frames / rate, 3) if rate else 0.0,
                    "audio_format": f"PCM {width * 8}-bit WAV",
                }
            )
    except (wave.Error, EOFError, OSError) as exc:
        meta["error"] = f"could not read WAV header: {exc}"
    return meta


# ---------------------------------------------------------------------------
# Synthesis prompt
# ---------------------------------------------------------------------------

AUDACITY_SYNTHESIS_PROMPT = """\
You are designing a file-based desktop GUI benchmark task for Audacity (audio editor).

You are given:
- a specific seed .wav file that is ALREADY OPEN as a track in Audacity before the task starts
- screenshots from exploring this seed in Audacity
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
1. The task must be grounded in this exact seed .wav file, which is already open in Audacity.
2. The instruction must read like a natural user request describing the DESIRED RESULT (e.g. "Amplify the track by 6 dB and add a 2-second fade-out at the end, then export it as result.wav"). Do NOT write click-by-click steps. Put operational hints in `task_guidance`, not in `instruction`.
3. The task must plausibly require the given tool chain. Prefer one to three coherent audio edits that are directly supported by the seed (its duration, channels, and content from the metadata).
3a. Optimize for reliability — prefer tasks completable in 6-12 actions.
3b. Prefer concrete, verifiable audio operations: amplify/normalize (level change), fade-in/fade-out (envelope), reverse, change-pitch/change-speed (transform), add a label, export to a target file.
3c. The seed is ALREADY OPEN. Do NOT ask the agent to import or open the file. The agent edits the open track and EXPORTS the result.
3d. Every task MUST end with the agent EXPORTING a WAV to a specific path under /home/user/Documents/ (this exported file is what gets verified).
3e. **IMPORTANT**: Mix CLI and GUI operations to test both interaction modes sometimes. When the tool chain includes GUI tools (tools NOT starting with 'audacity_'), incorporate them naturally into the task to test visual interaction capabilities like dragging selections, adjusting sliders, or clicking menus.
4. The setup stays light: only place the seed .wav and launch Audacity (the harness handles this).
5. The evaluator must be a Python verifier with entrypoint `verify`.
6. The verifier inspects the EXPORTED WAV using Python's stdlib `wave` module (and optionally `audioop`/manual sample math), NOT the Audacity project.
6a. Result path policy: set `result_vm_path` to the EXPORTED wav path the instruction names (e.g. /home/user/Documents/result.wav). Make `verifier_code` inspect only the `result` argument.
6b. Use a small rubric of 3-5 independent checks with partial credit, each tied to the requested audio change. Examples of checkable WAV properties:
    - duration / frame count (e.g. change-speed alters duration; trim changes length)
    - channel count (e.g. mix stereo to mono)
    - sample rate
    - peak amplitude (amplify raises peak; normalize sets a target peak)
    - RMS level (amplify/normalize change RMS)
    - fade envelope: compare RMS of the first/last N samples vs the middle (fade-in → quiet start; fade-out → quiet end)
    - reverse: correlate the exported samples against the time-reversed seed
6c. Read sample data with `wave` + `struct` (or `audioop.rms`/`audioop.max`). Handle missing/short files gracefully and return 0.0.
6d. The unchanged seed (merely re-exported with no edit) should score at most a tiny guard value (< 0.1). Do NOT award credit for properties already true in the seed. Tie each scoring check to the requested CHANGE.
7. The verifier runs under plain `python3` on the VM (stdlib only: wave, struct, math, audioop, os).
8. Keep the setup deterministic.

Return ONLY one JSON block in this shape:
```json
{
  "instruction": "natural language task that starts from an already-open Audacity track and ends with an exported wav",
  "why_this_task_fits_this_seed": "one concise sentence",
  "seed_id": "seed identifier",
  "seed_resource": {
    "local_path": "resources/seed.wav",
    "vm_path": "/home/user/Documents/seed.wav",
    "format": "wav"
  },
  "light_setup_spec": {
    "files_to_place": [
      {
        "resource_path": "resources/seed.wav",
        "path": "/home/user/Documents/seed.wav"
      }
    ],
    "app_launch": {
      "command": ["audacity", "/home/user/Documents/seed.wav"],
      "window_title": "Audacity"
    }
  },
  "evaluator": {
    "kind": "python_verifier",
    "entrypoint": "verify"
  },
  "verifier_code": "import os, wave, struct, math, audioop\\n\\ndef verify(result, expected, **kwargs) -> float:\\n    if not result or not os.path.exists(result):\\n        return 0.0\\n    try:\\n        wf = wave.open(result, 'r')\\n    except Exception:\\n        return 0.0\\n    # inspect exported WAV properties tied to the requested edit\\n    return 0.0",
  "task_guidance": "short guidance: the seed is already open; use the live CLI to edit then export",
  "result_vm_path": "/home/user/Documents/result.wav",
  "expected": {
    "type": "rule",
    "rules": {}
  },
  "snapshot": "desktop",
  "source": "file_based_synthesis",
  "related_apps": ["audacity"]
}
```
"""


# ---------------------------------------------------------------------------
# Tool semantic tokens (for instruction coverage validation)
# ---------------------------------------------------------------------------

AUDACITY_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "audacity_import": ("import", "open", "load", "track"),
    "audacity_get_info": ("inspect", "info", "tracks", "state"),
    "audacity_select_all": ("select", "all", "entire"),
    "audacity_select_time": ("select", "region", "range", "from", "between", "seconds"),
    "audacity_select_tracks": ("select", "track"),
    "audacity_track_new": ("new", "add", "track"),
    "audacity_amplify": ("amplify", "gain", "louder", "boost", "db", "volume", "amplitude"),
    "audacity_normalize": ("normalize", "peak", "level", "db"),
    "audacity_fade_in": ("fade", "in", "fade-in", "fade in"),
    "audacity_fade_out": ("fade", "out", "fade-out", "fade out"),
    "audacity_reverse": ("reverse", "backward", "reversed"),
    "audacity_change_pitch": ("pitch", "semitone", "higher", "lower", "transpose"),
    "audacity_change_speed": ("speed", "faster", "slower", "tempo", "rate"),
    "audacity_label_add": ("label", "marker", "mark", "annotate"),
    "audacity_export": ("export", "render", "save", "wav", "output", "result"),
    "audacity_run": ("effect", "command", "apply"),
}


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


@register_adapter
class AudacityAdapter(AppAdapter):
    """Adapter for Audacity, driven live via mod-script-pipe."""

    name = "audacity"
    supported_formats = ["wav"]

    # -- introspection -----------------------------------------------------

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        meta = _probe_wav(seed.local_path)
        # Merge in any rich metadata already present on the seed manifest
        # (dominant frequencies, has_fade, timeline_events, audacity_task_uses…).
        for key in (
            "dominant_frequencies_hz",
            "frequency_range_hz",
            "has_silence",
            "has_fade",
            "timeline_events",
            "audacity_task_uses",
            "agent_text",
            "description",
        ):
            if key in seed.metadata and key not in meta:
                meta[key] = seed.metadata[key]
        (output_dir / f"{seed.seed_id}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return meta

    # -- VM paths / preparation -------------------------------------------

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        name = Path(seed.local_path).name
        vm_path = f"/home/user/Documents/{name}"
        return {"source_vm_path": vm_path, "launch_vm_path": vm_path}

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        """Upload the seed and ENABLE mod-script-pipe in the real Audacity.

        Sequence: launch Audacity once so it creates audacity.cfg (module
        defaults to '4' = ask), kill it, flip ONLY the module value line to '1'
        with a tightly-anchored sed (the ModulePath/ModuleDateTime lines also
        contain 'mod-script-pipe=' but their values are not bare integers), then
        leave Audacity stopped — build_launch_cmd does the real launch.
        """
        paths = self.get_vm_paths(seed)
        vm.shell("mkdir -p /home/user/Documents", wait=0)
        if not vm.upload_file(seed.local_path, paths["source_vm_path"]):
            raise RuntimeError(f"Failed to upload seed to VM: {seed.local_path}")

        old_timeout = vm.timeout
        vm.timeout = max(vm.timeout, 60)
        try:
            # 1. First launch to create the config (if not already enabled).
            already = vm.shell(
                f"grep -qxE 'mod-script-pipe=1' {_AUDACITY_CFG} && echo ENABLED || echo NO",
                wait=0,
            )
            if "ENABLED" not in (already.get("stdout") or ""):
                vm.shell("pkill -9 -f audacity 2>/dev/null; sleep 2", wait=0)
                vm.shell(
                    "GDK_BACKEND=x11 DISPLAY=:0 audacity > /tmp/audacity_cfg_init.log 2>&1 &",
                    wait=0,
                )
                vm.shell("sleep 20", wait=0)  # let it create the cfg
                vm.shell("pkill -9 -f audacity 2>/dev/null; sleep 3", wait=0)
                # 2. Flip ONLY the bare-integer value line to 1.
                vm.shell(
                    f"sed -i -E 's/^mod-script-pipe=[0-9]+$/mod-script-pipe=1/' {_AUDACITY_CFG}",
                    wait=0,
                )
                check = vm.shell(
                    f"grep -qxE 'mod-script-pipe=1' {_AUDACITY_CFG} && echo OK || echo FAIL",
                    wait=0,
                )
                if "OK" not in (check.get("stdout") or ""):
                    # Fallback: append a [Module] section.
                    vm.shell(
                        f"printf '[Module]\\nmod-script-pipe=1\\n' >> {_AUDACITY_CFG}",
                        wait=0,
                    )
        finally:
            vm.timeout = old_timeout
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        # Open the seed so it is visible as a track from the first screenshot.
        # The module is already enabled, so the script pipe comes up on launch.
        return (
            f"GDK_BACKEND=x11 DISPLAY=:0 audacity '{vm_paths['launch_vm_path']}' "
            f"> /tmp/audacity.log 2>&1 &"
        )

    def build_kill_cmd(self) -> str:
        return "pkill -9 -f audacity || true"

    def get_app_launch_wait(self) -> float:
        # Cold start + module load + script-pipe FIFO creation.
        return 26.0

    def get_readiness_command(self) -> str | None:
        # Pipe FIFOs exist once Audacity loaded mod-script-pipe.
        return (
            "test -e /tmp/audacity_script_pipe.to.$(id -u) "
            "&& echo available || echo waiting"
        )

    def get_post_launch_commands(self, seed: SeedRecord, vm_paths: dict[str, str]) -> list[str]:
        # Dismiss the "Welcome to Audacity!" dialog so it doesn't cover the
        # waveform in screenshots. (Pipe works regardless, but a clean view
        # helps the explore agent and VLM judge.)
        return ["DISPLAY=:0 wmctrl -c 'Welcome to Audacity' 2>/dev/null || true"]

    # -- exploration / description ----------------------------------------

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        dur = seed.metadata.get("duration_seconds", "?")
        ch = seed.metadata.get("channels", "?")
        return (
            f"Explore this Audacity audio project: {seed.seed_id} "
            f"({ch}-channel, {dur}s). The seed waveform is already open as a track. "
            f"Focus on audio editing affordances: the Effect menu (amplify, normalize, "
            f"fade in/out, reverse, change pitch/speed, echo), selecting time regions on "
            f"the waveform, adding labels, track controls (gain, pan, mute, solo), and "
            f"File > Export Audio. Note which effects visibly change the waveform shape."
        )

    def get_app_description(self) -> str:
        return (
            "Audacity — open-source multi-track audio editor. "
            "A project holds one or more audio tracks shown as waveforms on a timeline, "
            "plus optional label tracks. Typical operations: select a time region, apply "
            "Effects (Amplify, Normalize, Fade In/Out, Reverse, Change Pitch, Change "
            "Speed, Echo), adjust track gain/pan/mute/solo, add labels/markers, and "
            "export the mix to an audio file (WAV/MP3/FLAC). Effects act on the current "
            "selection; export mixes all tracks down to one file. The main UI: transport "
            "toolbar (top), track panels with waveforms (left controls), timeline ruler, "
            "and the menu bar (File, Edit, Select, Effect, Tracks, Analyze)."
        )

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        from task_weave.synthesis.explore.goals import DEFAULT_GOAL_ORDER

        return list(DEFAULT_GOAL_ORDER)

    # -- synthesis ---------------------------------------------------------

    def get_synthesis_prompt(self) -> str:
        return AUDACITY_SYNTHESIS_PROMPT

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return AUDACITY_TOOL_SEMANTIC_TOKENS

    def get_cli_registry(self) -> list[dict[str, Any]]:
        from task_weave.synthesis.cli_tools import load_cli_registry

        return load_cli_registry("audacity")

    def get_cli_gui_sync_hint(self) -> str:
        # Method B's payoff: CLI edits hit the real Audacity directly, so the
        # GUI is ALWAYS in sync. No reload step. Only remind about export.
        return (
            "- **Audacity live CLI (`cli-anything-audacity-live`):**\n"
            "  Every CLI edit is applied to the REAL running Audacity and is\n"
            "  immediately visible in the GUI waveform — there is NO reload step.\n"
            "  The seed audio is already open as a track; edit it directly (do NOT\n"
            "  re-import it).\n"
            "  Effects act on the current selection: a command with `--start/--end`\n"
            "  affects that region; without them it affects the whole project.\n"
            "  Your FINAL step must EXPORT the result with\n"
            "  `cli-anything-audacity-live export <path> --channels <1|2>` — only the\n"
            "  exported WAV is scored. Confirm the waveform reflects your edits before\n"
            "  exporting."
        )

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        spec: dict[str, Any] = {
            "files_to_place": [
                {
                    "resource_path": f"resources/{Path(seed.local_path).name}",
                    "path": paths["source_vm_path"],
                }
            ],
            "app_launch": {
                "command": (
                    "GDK_BACKEND=x11 "
                    f"audacity {shlex.quote(paths['launch_vm_path'])} "
                    ">/tmp/audacity.log 2>&1 &"
                ),
                "window_title": "Audacity",
                "post_launch": self.get_post_launch_commands(seed, paths),
                "readiness_command": self.get_readiness_command(),
                "launch_wait_seconds": self.get_app_launch_wait(),
            },
            "setup_notes": (
                "The harness uploads the WAV, enables Audacity mod-script-pipe, "
                "launches Audacity with this exact WAV already open, and installs "
                "cli-anything-audacity-live before the agent acts."
            ),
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

    # -- validation --------------------------------------------------------

    def get_procedural_tokens(self) -> tuple[str, ...]:
        return ("step 1", "step 2", "first,", "then,", "next,", "finally,", "click ")

    def validate_export_task(self, pkg: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        result_vm_path = str(pkg.get("result_vm_path", "") or "")
        if not result_vm_path.lower().endswith((".wav", ".mp3", ".flac", ".ogg", ".aiff")):
            errors.append(
                "audacity tasks must verify an exported audio file; "
                f"result_vm_path should be an exported audio path, got {result_vm_path!r}"
            )
        return errors
