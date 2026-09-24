#!/usr/bin/env python3
"""cli-anything-audacity-live — drive a LIVE Audacity GUI via mod-script-pipe.

Unlike the decoupled cli-anything-audacity (which edits its own JSON project and
renders WAVs in pure Python), this CLI sends scripting commands to the REAL
running Audacity process. Every edit is immediately visible in the GUI, and
state persists in Audacity between separate CLI invocations (the running app
holds the project), so the agent can issue discrete commands without a REPL.

Each command prints a JSON result: {"ok": bool, "command"/"commands", "response"...}.

Effect commands operate on the CURRENT selection. Use `select-all`,
`select-time`, or pass --start/--end to set the region first.
"""

from __future__ import annotations

import json
import math
import sys

import click

from cli_anything_audacity_live.pipe_client import AudacityPipe, PipeError


def _emit(data: dict) -> None:
    click.echo(json.dumps(data, ensure_ascii=False))


def _connect() -> AudacityPipe:
    pipe = AudacityPipe()
    pipe.connect()
    return pipe


def _run_chain(commands: list[str], timeout: float = 30.0) -> dict:
    """Connect, run a sequence of scripting commands, return aggregate result."""
    steps = []
    try:
        pipe = _connect()
    except PipeError as exc:
        return {"ok": False, "error": str(exc), "type": "pipe_unavailable"}
    try:
        all_ok = True
        for cmd in commands:
            res = pipe.run(cmd, timeout=timeout)
            steps.append(res)
            if not res["ok"]:
                all_ok = False
                break
        return {"ok": all_ok, "steps": steps}
    finally:
        pipe.close()


def _q(value: str) -> str:
    """Quote a value for a scripting command (wrap in double quotes)."""
    v = str(value).replace('"', '\\"')
    return f'"{v}"'


def _select_region(start: float | None, end: float | None) -> list[str]:
    """Selection prefix for an effect.

    If an explicit [start, end] is given, select that time range. Otherwise
    SelectAll, so an effect with no region always applies to the WHOLE project
    rather than to whatever region a previous command happened to leave selected
    (selection state persists in the live Audacity between CLI invocations).
    """
    if start is not None and end is not None:
        return [f"SelectTime: Start={start} End={end}"]
    return ["SelectAll"]


@click.group()
def cli():
    """Drive a live Audacity GUI via mod-script-pipe."""


# -- inspection ------------------------------------------------------------

@cli.command("get-info")
@click.option("--type", "info_type", type=click.Choice(["Tracks", "Clips", "Labels"]),
              default="Tracks", help="What to query")
def get_info(info_type):
    """Query live project state (tracks/clips/labels) as JSON."""
    result = _run_chain([f"GetInfo: Type={info_type} Format=JSON"])
    # Try to extract the embedded JSON payload for convenience
    if result.get("ok") and result.get("steps"):
        resp = result["steps"][0]["response"]
        payload = _extract_json(resp)
        if payload is not None:
            result["data"] = payload
    _emit(result)


def _extract_json(resp: str):
    try:
        start = next(i for i, c in enumerate(resp) if c in "[{")
        end = max(resp.rfind("]"), resp.rfind("}"))
        return json.loads(resp[start:end + 1])
    except Exception:
        return None


@cli.command("run")
@click.argument("command")
def run_raw(command):
    """Send a raw Audacity scripting command (escape hatch)."""
    _emit(_run_chain([command]))


# -- import / tracks -------------------------------------------------------

@cli.command("import")
@click.argument("path")
def import_audio(path):
    """Import an audio file into the project as a new track."""
    _emit(_run_chain([f"Import2: Filename={_q(path)}"]))


@cli.command("track-new")
@click.option("--type", "track_type", type=click.Choice(["mono", "stereo"]),
              default="mono", help="New track channel layout")
def track_new(track_type):
    """Add a new empty audio track."""
    cmd = "NewMonoTrack" if track_type == "mono" else "NewStereoTrack"
    _emit(_run_chain([cmd]))


@cli.command("remove-tracks")
def remove_tracks():
    """Remove the currently selected track(s)."""
    _emit(_run_chain(["RemoveTracks"]))


# -- selection -------------------------------------------------------------

@cli.command("select-all")
def select_all():
    """Select all audio in all tracks."""
    _emit(_run_chain(["SelectAll"]))


@cli.command("select-time")
@click.argument("start", type=float)
@click.argument("end", type=float)
def select_time(start, end):
    """Select a time range [start, end] in seconds."""
    _emit(_run_chain([f"SelectTime: Start={start} End={end}"]))


@cli.command("select-tracks")
@click.argument("track", type=int)
@click.option("--count", type=int, default=1, help="Number of tracks to select")
def select_tracks(track, count):
    """Select track(s) by index (0-based)."""
    _emit(_run_chain([f"SelectTracks: Track={track} TrackCount={count} Mode=Set"]))


# -- effects (operate on current selection) --------------------------------

@cli.command("amplify")
@click.option("--gain-db", type=float, required=True, help="Gain in dB (e.g. 6.0)")
@click.option("--start", type=float, default=None, help="Optional region start (s)")
@click.option("--end", type=float, default=None, help="Optional region end (s)")
def amplify(gain_db, start, end):
    """Amplify the selection by a dB amount."""
    ratio = 10.0 ** (gain_db / 20.0)
    cmds = _select_region(start, end) + [f"Amplify: Ratio={ratio:.6f}"]
    _emit(_run_chain(cmds))


@cli.command("normalize")
@click.option("--peak-db", type=float, default=-1.0, help="Target peak level in dB")
@click.option("--remove-dc/--keep-dc", default=True, help="Remove DC offset")
@click.option("--start", type=float, default=None)
@click.option("--end", type=float, default=None)
def normalize(peak_db, remove_dc, start, end):
    """Normalize the selection to a target peak level."""
    dc = 1 if remove_dc else 0
    cmds = _select_region(start, end) + [
        f"Normalize: PeakLevel={peak_db} ApplyGain=1 RemoveDcOffset={dc}"
    ]
    _emit(_run_chain(cmds))


@cli.command("fade-in")
@click.option("--start", type=float, default=None, help="Region start (s)")
@click.option("--end", type=float, default=None, help="Region end (s)")
def fade_in(start, end):
    """Apply a linear fade-in across the selection (or given region)."""
    cmds = _select_region(start, end) + ["FadeIn"]
    _emit(_run_chain(cmds))


@cli.command("fade-out")
@click.option("--start", type=float, default=None, help="Region start (s)")
@click.option("--end", type=float, default=None, help="Region end (s)")
def fade_out(start, end):
    """Apply a linear fade-out across the selection (or given region)."""
    cmds = _select_region(start, end) + ["FadeOut"]
    _emit(_run_chain(cmds))


@cli.command("reverse")
@click.option("--start", type=float, default=None)
@click.option("--end", type=float, default=None)
def reverse(start, end):
    """Reverse the selected audio."""
    cmds = _select_region(start, end) + ["Reverse"]
    _emit(_run_chain(cmds))


@cli.command("change-pitch")
@click.option("--percent", type=float, required=True,
              help="Pitch change percentage (e.g. 10 raises pitch)")
@click.option("--start", type=float, default=None)
@click.option("--end", type=float, default=None)
def change_pitch(percent, start, end):
    """Change pitch of the selection by a percentage (without changing tempo)."""
    cmds = _select_region(start, end) + [f"ChangePitch: Percentage={percent}"]
    _emit(_run_chain(cmds))


@cli.command("change-speed")
@click.option("--percent", type=float, required=True,
              help="Speed change percentage (e.g. 50 = 1.5x faster... see Audacity)")
@click.option("--start", type=float, default=None)
@click.option("--end", type=float, default=None)
def change_speed(percent, start, end):
    """Change speed of the selection by a percentage (changes pitch too)."""
    cmds = _select_region(start, end) + [f"ChangeSpeed: Percentage={percent}"]
    _emit(_run_chain(cmds))


# -- labels ----------------------------------------------------------------

@cli.command("label-add")
@click.argument("start", type=float)
@click.option("--end", type=float, default=None, help="End time (point label if omitted)")
@click.option("--text", default="", help="Label text")
def label_add(start, end, text):
    """Add a label at a time position (point or range)."""
    end_v = end if end is not None else start
    cmds = [
        f"SelectTime: Start={start} End={end_v}",
        "AddLabel",
        f"SetLabel: Label=0 Text={_q(text)} Start={start} End={end_v}",
    ]
    _emit(_run_chain(cmds))


# -- export ----------------------------------------------------------------

@cli.command("export")
@click.argument("path")
@click.option("--channels", type=int, default=None, help="NumChannels (1 or 2)")
@click.option("--selection-only", is_flag=True, default=False,
              help="Export only the current selection instead of the whole project")
def export(path, channels, selection_only):
    """Mix down and export the project to an audio file (WAV by default).

    By default the whole project is exported (SelectAll first), because the live
    Audacity may still have a narrow region selected from a previous command and
    Export2 honours the current selection.
    """
    cmds: list[str] = []
    if not selection_only:
        cmds.append("SelectAll")
    cmd = f"Export2: Filename={_q(path)}"
    if channels:
        cmd += f" NumChannels={channels}"
    cmds.append(cmd)
    _emit(_run_chain(cmds, timeout=60.0))


def main():
    cli()


if __name__ == "__main__":
    main()
