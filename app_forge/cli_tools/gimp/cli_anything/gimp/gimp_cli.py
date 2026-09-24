#!/usr/bin/env python3
"""GIMP CLI — A stateful command-line interface for image editing.

This CLI provides full image editing capabilities using Pillow as the
backend engine, with a project format that tracks layers, filters,
and history.

Usage:
    # One-shot commands
    python3 -m cli.gimp_cli project new --width 1920 --height 1080
    python3 -m cli.gimp_cli layer add-from-file photo.jpg --name "Background"
    python3 -m cli.gimp_cli filter add brightness --layer 0 --param factor=1.3

    # Interactive REPL
    python3 -m cli.gimp_cli repl
"""

import sys
import os
import json
import shlex
import re
import click
from typing import Optional

# Add parent to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cli_anything.gimp.core.session import Session
from cli_anything.gimp.core import project as proj_mod
from cli_anything.gimp.core import layers as layer_mod
from cli_anything.gimp.core import filters as filt_mod
from cli_anything.gimp.core import canvas as canvas_mod
from cli_anything.gimp.core import media as media_mod
from cli_anything.gimp.core import export as export_mod
from cli_anything.gimp.live.client import LiveBackendError, LiveClient, ScriptFuClient, script_fu_string
from cli_anything.gimp.live.install import install_plugin, plugin_source_path

# Global session state
_session: Optional[Session] = None
_json_output = False
_repl_mode = False
_backend = "auto"
_live_host = "127.0.0.1"
_live_port = 10008
_live_timeout = 20.0


def get_session() -> Session:
    global _session
    if _session is None:
        _session = Session()
    return _session


def use_live_backend() -> bool:
    return _backend == "live"


def _live_backend_available(timeout: float = 1.0) -> bool:
    try:
        ScriptFuClient(host=_live_host, port=_live_port, timeout=timeout).eval("(gimp-image-list)")
        return True
    except LiveBackendError:
        return False


def live_request(method: str, params: dict | None = None):
    return script_fu_live_request(method, params or {})


def _script_fu() -> ScriptFuClient:
    return ScriptFuClient(host=_live_host, port=_live_port, timeout=_live_timeout)


def _sf_eval(expr: str) -> str:
    return _script_fu().eval(expr)


def _sf_success(expr: str) -> dict:
    body = _sf_eval(expr)
    return {"ok": True, "response": body.strip()}


def _sf_text(body: str) -> str:
    text = str(body or "").strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        try:
            return json.loads(text)
        except Exception:
            return text[1:-1].replace('\\"', '"').replace("\\n", "\n")
    return text


def _sf_color_rgb(color: str) -> tuple[int, int, int]:
    c = str(color or "#000000").strip()
    named = {
        "white": "#ffffff",
        "black": "#000000",
        "red": "#ff0000",
        "green": "#00ff00",
        "blue": "#0000ff",
    }
    c = named.get(c.lower(), c)
    if c.startswith("#"):
        c = c[1:]
    if len(c) != 6:
        raise LiveBackendError(f"Unsupported color: {color!r}")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _sf_layer_mode(value: str) -> str:
    key = str(value or "normal").strip().lower().replace("-", "_").replace(" ", "_")
    modes = {
        "normal": "NORMAL-MODE",
        "multiply": "MULTIPLY-MODE",
        "screen": "SCREEN-MODE",
        "overlay": "OVERLAY-MODE",
        "darken": "DARKEN-ONLY-MODE",
        "lighten": "LIGHTEN-ONLY-MODE",
        "addition": "ADDITION-MODE",
        "subtract": "SUBTRACT-MODE",
        "difference": "DIFFERENCE-MODE",
        "grain_merge": "GRAIN-MERGE-MODE",
        "grain_extract": "GRAIN-EXTRACT-MODE",
    }
    if key not in modes:
        raise LiveBackendError(f"Unsupported live layer mode: {value}")
    return modes[key]


def _filter_value(params: dict, *names: str, default: float) -> float:
    for name in names:
        if name in params:
            return float(params[name])
    return float(default)


def script_fu_live_request(method: str, params: dict) -> dict | list:
    """Dispatch a CLI method to GIMP 2.x Script-Fu server expressions."""
    if method == "session.status":
        body = _sf_eval("(gimp-image-list)")
        return {"backend": "live-script-fu", "has_active_image": "#(" in body or "vector" in body.lower(), "raw": body.strip()}

    if method == "project.info":
        return script_fu_live_request("canvas.info", params)

    if method == "project.save":
        return _sf_success(
            '(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)))'
            '  (gimp-file-save RUN-NONINTERACTIVE img (car (gimp-image-get-active-drawable img))'
            '                  (car (gimp-image-get-filename img)) (car (gimp-image-get-filename img)))'
            '  "ok")'
        )

    if method == "project.open":
        raw_path = str(params["path"])
        if raw_path.endswith(".gimp-cli.json"):
            return script_fu_live_request("project.info", params)
        path = script_fu_string(raw_path)
        return _sf_success(f'(gimp-file-load RUN-NONINTERACTIVE {path} {path})')

    if method == "canvas.info":
        body = _sf_eval(
            '(let* ((imgs (cadr (gimp-image-list)))'
            '       (img (vector-ref imgs 0)))'
            '  (string-append (number->string (car (gimp-image-width img))) "x"'
            '                 (number->string (car (gimp-image-height img))) " layers="'
            '                 (number->string (car (gimp-image-get-layers img)))))'
        )
        text = _sf_text(body)
        result = {"raw": text}
        m = re.match(r"(\d+)x(\d+)\s+layers=(\d+)", text)
        if m:
            result.update({"width": int(m.group(1)), "height": int(m.group(2)), "layer_count": int(m.group(3))})
        return result

    if method == "canvas.resize":
        width = int(params["width"])
        height = int(params["height"])
        return _sf_success(
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)))'
            f'  (gimp-image-resize img {width} {height} 0 0)'
            f'  (gimp-displays-flush) "ok")'
        )

    if method == "canvas.scale":
        width = int(params["width"])
        height = int(params["height"])
        return _sf_success(
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)))'
            f'  (gimp-image-scale img {width} {height})'
            f'  (gimp-displays-flush) "ok")'
        )

    if method == "canvas.crop":
        left = int(params["left"])
        top = int(params["top"])
        right = int(params["right"])
        bottom = int(params["bottom"])
        return _sf_success(
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)))'
            f'  (gimp-image-crop img {right-left} {bottom-top} {left} {top})'
            f'  (gimp-displays-flush) "ok")'
        )

    if method == "canvas.mode":
        mode = str(params["mode"]).upper()
        proc = {
            "RGB": "(gimp-image-convert-rgb img)",
            "RGBA": "(gimp-image-convert-rgb img)",
            "L": "(gimp-image-convert-grayscale img)",
            "LA": "(gimp-image-convert-grayscale img)",
            "P": '(gimp-image-convert-indexed img NO-DITHER MAKE-PALETTE 256 FALSE FALSE "")',
        }.get(mode)
        if proc is None:
            raise LiveBackendError(f"Unsupported live canvas mode: {mode}")
        return _sf_success(
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)))'
            f'  {proc} (gimp-displays-flush) "ok")'
        )

    if method == "canvas.dpi":
        dpi = int(params["dpi"])
        return _sf_success(
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)))'
            f'  (gimp-image-set-resolution img {dpi} {dpi})'
            f'  "ok")'
        )

    if method == "layer.list":
        body = _sf_eval(
            '(let* ((imgs (cadr (gimp-image-list)))'
            '       (img (vector-ref imgs 0))'
            '       (layers (cadr (gimp-image-get-layers img)))'
            '       (n (vector-length layers)))'
            '  (let loop ((i 0) (acc ""))'
            '    (if (= i n) acc'
            '      (let* ((lyr (vector-ref layers i))'
            '             (name (car (gimp-item-get-name lyr))))'
            '        (loop (+ i 1) (string-append acc (number->string i) ":" name "\\n"))))))'
        )
        rows = []
        for line in _sf_text(body).splitlines():
            if ":" in line:
                index, name = line.split(":", 1)
                try:
                    rows.append({"index": int(index), "name": name})
                except ValueError:
                    pass
        return rows

    if method == "layer.new":
        name = script_fu_string(params.get("name") or "New Layer")
        width = params.get("width") or "(car (gimp-image-width img))"
        height = params.get("height") or "(car (gimp-image-height img))"
        opacity = float(params.get("opacity", 1.0)) * 100.0
        expr = (
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)) '
            f'       (layer (car (gimp-layer-new img {width} {height} RGBA-IMAGE {name} {opacity:.2f} NORMAL-MODE))))'
            f'  (gimp-image-insert-layer img layer 0 0)'
            f'  (gimp-displays-flush)'
            f'  (car (gimp-item-get-name layer)))'
        )
        return _sf_success(expr)

    if method == "layer.add_from_file":
        path = script_fu_string(str(params["path"]))
        name = params.get("name")
        position = int(params.get("position") if params.get("position") is not None else 0)
        opacity = float(params.get("opacity", 1.0)) * 100.0
        set_name = f"(gimp-item-set-name layer {script_fu_string(str(name))})" if name else ""
        expr = (
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)) '
            f'       (layer (car (gimp-file-load-layer RUN-NONINTERACTIVE img {path}))))'
            f'  (gimp-image-insert-layer img layer 0 {position})'
            f'  {set_name}'
            f'  (gimp-layer-set-opacity layer {opacity:.2f})'
            f'  (gimp-displays-flush) "ok")'
        )
        return _sf_success(expr)

    if method == "layer.set":
        index = int(params["index"])
        prop = str(params["prop"])
        value = params["value"]
        if prop == "name":
            action = f"(gimp-item-set-name layer {script_fu_string(str(value))})"
        elif prop == "opacity":
            action = f"(gimp-layer-set-opacity layer {float(value) * 100.0:.2f})"
        elif prop == "visible":
            action = f"(gimp-item-set-visible layer {'TRUE' if str(value).lower() in ('true','1','yes') else 'FALSE'})"
        elif prop == "mode":
            action = f"(gimp-layer-set-mode layer {_sf_layer_mode(str(value))})"
        elif prop in ("offset_x", "offset_y"):
            # Preserve the other offset by querying current offsets.
            if prop == "offset_x":
                action = f"(let* ((off (gimp-drawable-offsets layer))) (gimp-layer-set-offsets layer {int(value)} (cadr off)))"
            else:
                action = f"(let* ((off (gimp-drawable-offsets layer))) (gimp-layer-set-offsets layer (car off) {int(value)}))"
        else:
            raise LiveBackendError(f"Unsupported live layer property: {prop}")
        expr = (
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)) '
            f'       (layers (cadr (gimp-image-get-layers img))) (layer (vector-ref layers {index})))'
            f'  {action} (gimp-displays-flush) "ok")'
        )
        return _sf_success(expr)

    if method == "layer.duplicate":
        index = int(params["index"])
        expr = (
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)) '
            f'       (layers (cadr (gimp-image-get-layers img))) (layer (vector-ref layers {index}))'
            f'       (copy (car (gimp-layer-copy layer TRUE))))'
            f'  (gimp-image-insert-layer img copy 0 {index}) (gimp-displays-flush) "ok")'
        )
        return _sf_success(expr)

    if method == "layer.remove":
        index = int(params["index"])
        expr = (
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)) '
            f'       (layers (cadr (gimp-image-get-layers img))) (layer (vector-ref layers {index})))'
            f'  (gimp-image-remove-layer img layer) (gimp-displays-flush) "ok")'
        )
        return _sf_success(expr)

    if method == "layer.move":
        index = int(params["index"])
        to = int(params["to"])
        expr = (
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)) '
            f'       (layers (cadr (gimp-image-get-layers img))) (layer (vector-ref layers {index})))'
            f'  (gimp-image-reorder-item img layer 0 {to}) (gimp-displays-flush) "ok")'
        )
        return _sf_success(expr)

    if method == "layer.flatten":
        return _sf_success(
            '(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)))'
            '  (gimp-image-flatten img) (gimp-displays-flush) "ok")'
        )

    if method == "layer.merge_down":
        index = int(params["index"])
        return _sf_success(
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)) '
            f'       (layers (cadr (gimp-image-get-layers img))) (layer (vector-ref layers {index})))'
            f'  (gimp-image-merge-down img layer EXPAND-AS-NECESSARY) (gimp-displays-flush) "ok")'
        )

    if method == "draw.rect":
        index = int(params.get("layer", 0))
        x1, y1, x2, y2 = (int(params[k]) for k in ("x1", "y1", "x2", "y2"))
        fill = params.get("fill")
        outline = params.get("outline")
        line_width = max(1, int(params.get("width", 1)))
        fill_expr = ""
        if fill:
            r, g, b = _sf_color_rgb(fill)
            fill_expr = (
                f'  (gimp-context-set-foreground (list {r} {g} {b}))'
                f'  (gimp-image-select-rectangle img CHANNEL-OP-REPLACE {min(x1,x2)} {min(y1,y2)} {abs(x2-x1)} {abs(y2-y1)})'
                f'  (gimp-edit-fill layer FOREGROUND-FILL)'
                f'  (gimp-selection-none img)'
            )
        stroke_expr = ""
        if outline:
            r, g, b = _sf_color_rgb(outline)
            stroke_expr = (
                f'  (gimp-context-set-foreground (list {r} {g} {b}))'
                f'  (gimp-context-set-line-width {line_width})'
                f'  (gimp-image-select-rectangle img CHANNEL-OP-REPLACE {min(x1,x2)} {min(y1,y2)} {abs(x2-x1)} {abs(y2-y1)})'
                f'  (gimp-edit-stroke layer)'
                f'  (gimp-selection-none img)'
            )
        if not fill_expr and not stroke_expr:
            r, g, b = _sf_color_rgb("#000000")
            fill_expr = (
                f'  (gimp-context-set-foreground (list {r} {g} {b}))'
                f'  (gimp-image-select-rectangle img CHANNEL-OP-REPLACE {min(x1,x2)} {min(y1,y2)} {abs(x2-x1)} {abs(y2-y1)})'
                f'  (gimp-edit-fill layer FOREGROUND-FILL)'
                f'  (gimp-selection-none img)'
            )
        expr = (
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)) '
            f'       (layers (cadr (gimp-image-get-layers img))) (layer (vector-ref layers {index})))'
            f'{fill_expr}'
            f'{stroke_expr}'
            f'  (gimp-displays-flush) "ok")'
        )
        return _sf_success(expr)

    if method == "draw.text":
        text = script_fu_string(str(params["text"]))
        x = int(params.get("x", 0))
        y = int(params.get("y", 0))
        size = int(params.get("size", 24))
        font = script_fu_string(str(params.get("font") or "Sans"))
        r, g, b = _sf_color_rgb(params.get("color") or "#000000")
        expr = (
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)))'
            f'  (gimp-context-set-foreground (list {r} {g} {b}))'
            f'  (gimp-text-fontname img -1 {x} {y} {text} 0 TRUE {size} PIXELS {font})'
            f'  (gimp-displays-flush) "ok")'
        )
        return _sf_success(expr)

    if method == "filter.add":
        name = str(params["name"]).strip().lower().replace("-", "_")
        index = int(params.get("layer", 0))
        p = params.get("params") or {}
        action = None
        if name == "gaussian_blur":
            radius = float(p.get("radius", 2.0))
            action = f"(plug-in-gauss RUN-NONINTERACTIVE img layer {radius:.2f} {radius:.2f} 0)"
        elif name == "box_blur":
            radius = float(p.get("radius", 2.0))
            action = f"(plug-in-gauss RUN-NONINTERACTIVE img layer {radius:.2f} {radius:.2f} 1)"
        elif name == "brightness":
            val = int(_filter_value(p, "value", "brightness", default=(float(p.get("factor", 1.0)) - 1.0) * 127))
            action = f"(gimp-brightness-contrast layer {val} 0)"
        elif name == "contrast":
            val = int(_filter_value(p, "value", "contrast", default=(float(p.get("factor", 1.0)) - 1.0) * 127))
            action = f"(gimp-brightness-contrast layer 0 {val})"
        elif name == "brightness_contrast":
            brightness = int(_filter_value(p, "brightness", "value", default=0))
            contrast = int(_filter_value(p, "contrast", default=0))
            action = f"(gimp-brightness-contrast layer {brightness} {contrast})"
        elif name == "saturation":
            val = int((float(p.get("factor", 1.0)) - 1.0) * 100)
            action = f"(gimp-drawable-hue-saturation layer HUE-RANGE-ALL 0 0 {val} 0)"
        elif name == "invert":
            action = "(gimp-drawable-invert layer FALSE)"
        elif name == "grayscale":
            action = "(gimp-drawable-desaturate layer DESATURATE-AVERAGE)"
        elif name == "posterize":
            action = f"(gimp-drawable-posterize layer {int(p.get('bits', 4))})"
        elif name == "equalize":
            action = "(gimp-drawable-equalize layer FALSE)"
        elif name == "autocontrast":
            action = "(gimp-drawable-levels layer HISTOGRAM-VALUE 0.0 1.0 FALSE 1.0 0.0 1.0 FALSE)"
        elif name == "flip_h":
            action = "(gimp-item-transform-flip-simple layer ORIENTATION-HORIZONTAL TRUE 0)"
        elif name == "flip_v":
            action = "(gimp-item-transform-flip-simple layer ORIENTATION-VERTICAL TRUE 0)"
        elif name == "rotate":
            angle = float(p.get("angle", 0.0)) * 0.017453292519943295
            action = f"(gimp-item-transform-rotate-default layer {angle:.6f} TRUE 0 0)"
        elif name == "resize":
            action = f"(gimp-layer-scale layer {int(p.get('width'))} {int(p.get('height'))} TRUE)"
        elif name == "crop":
            left, top = int(p.get("left", 0)), int(p.get("top", 0))
            right, bottom = int(p.get("right", 0)), int(p.get("bottom", 0))
            action = f"(gimp-layer-resize layer {right-left} {bottom-top} {-left} {-top})"
        elif name in ("sharpness", "unsharp_mask"):
            radius = float(p.get("radius", 2.0))
            percent = float(p.get("percent", 150)) / 100.0
            threshold = int(p.get("threshold", 3))
            action = f"(plug-in-unsharp-mask RUN-NONINTERACTIVE img layer {radius:.2f} {percent:.2f} {threshold})"
        elif name == "smooth":
            action = "(plug-in-gauss RUN-NONINTERACTIVE img layer 3 3 0)"
        elif name == "find_edges":
            action = "(plug-in-edge RUN-NONINTERACTIVE img layer 1 0 0)"
        elif name == "emboss":
            action = "(plug-in-emboss RUN-NONINTERACTIVE img layer 315.0 45.0 7 TRUE)"
        if action is None:
            raise LiveBackendError(f"Unsupported live filter: {name}")
        expr = (
            f'(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)) '
            f'       (layers (cadr (gimp-image-get-layers img))) (layer (vector-ref layers {index})))'
            f'  {action}'
            f'  (gimp-displays-flush) "ok")'
        )
        result = _sf_success(expr)
        result["filter"] = name
        return result

    if method == "filter.list":
        return {"filters": [], "note": "Live GIMP filters are applied immediately and are not stored as CLI-side filter entries."}

    if method in ("filter.set", "filter.remove"):
        return {"ok": True, "note": "Live GIMP filters are destructive/immediate; set/remove is a no-op."}

    if method == "export.render":
        path = script_fu_string(str(params["output_path"]))
        expr = (
            f'(let* ((imgs (cadr (gimp-image-list)))'
            f'       (img (vector-ref imgs 0))'
            f'       (copy (car (gimp-image-duplicate img)))'
            f'       (drawable (car (gimp-image-flatten copy))))'
            f'  (file-png-save RUN-NONINTERACTIVE copy drawable {path} {path} 0 6 1 1 1 1 1)'
            f'  (gimp-image-delete copy)'
            f'  {path})'
        )
        return _sf_success(expr)

    if method == "session.undo":
        return _sf_success(
            '(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)))'
            '  (gimp-image-undo img) (gimp-displays-flush) "ok")'
        )

    if method == "session.redo":
        return _sf_success(
            '(let* ((imgs (cadr (gimp-image-list))) (img (vector-ref imgs 0)))'
            '  (gimp-image-redo img) (gimp-displays-flush) "ok")'
        )

    if method == "session.history":
        return {"backend": "live-script-fu", "history": [], "note": "GIMP undo history is GUI-managed and not enumerated by this backend."}

    # Future GIMP 3 JSON-RPC fallback for unsupported direct Script-Fu methods.
    client = LiveClient(host=_live_host, port=_live_port, timeout=_live_timeout)
    return client.request(method, params)


def output(data, message: str = ""):
    if _json_output:
        click.echo(json.dumps(data, indent=2, default=str))
    else:
        if message:
            click.echo(message)
        if isinstance(data, dict):
            _print_dict(data)
        elif isinstance(data, list):
            _print_list(data)
        else:
            click.echo(str(data))


def _print_dict(d: dict, indent: int = 0):
    prefix = "  " * indent
    for k, v in d.items():
        if isinstance(v, dict):
            click.echo(f"{prefix}{k}:")
            _print_dict(v, indent + 1)
        elif isinstance(v, list):
            click.echo(f"{prefix}{k}:")
            _print_list(v, indent + 1)
        else:
            click.echo(f"{prefix}{k}: {v}")


def _print_list(items: list, indent: int = 0):
    prefix = "  " * indent
    for i, item in enumerate(items):
        if isinstance(item, dict):
            click.echo(f"{prefix}[{i}]")
            _print_dict(item, indent + 1)
        else:
            click.echo(f"{prefix}- {item}")


def handle_error(func):
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except LiveBackendError as e:
            if _json_output:
                click.echo(json.dumps({"error": str(e), "type": "live_backend"}))
            else:
                click.echo(f"Live backend error: {e}", err=True)
            if not _repl_mode:
                sys.exit(1)
        except FileNotFoundError as e:
            if _json_output:
                click.echo(json.dumps({"error": str(e), "type": "file_not_found"}))
            else:
                click.echo(f"Error: {e}", err=True)
            if not _repl_mode:
                sys.exit(1)
        except (ValueError, IndexError, RuntimeError) as e:
            if _json_output:
                click.echo(json.dumps({"error": str(e), "type": type(e).__name__}))
            else:
                click.echo(f"Error: {e}", err=True)
            if not _repl_mode:
                sys.exit(1)
        except FileExistsError as e:
            if _json_output:
                click.echo(json.dumps({"error": str(e), "type": "file_exists"}))
            else:
                click.echo(f"Error: {e}", err=True)
            if not _repl_mode:
                sys.exit(1)
    wrapper.__name__ = func.__name__
    wrapper.__doc__ = func.__doc__
    return wrapper


# ── Main CLI Group ──────────────────────────────────────────────
@click.group(invoke_without_command=True)
@click.option("--json", "use_json", is_flag=True, help="Output as JSON")
@click.option("--project", "project_path", type=str, default=None,
              help="Path to .gimp-cli.json project file")
@click.option("--backend", type=click.Choice(["auto", "sidecar", "live"]), default="auto",
              show_default=True, help="Execution backend")
@click.option("--live-host", default="127.0.0.1", show_default=True,
              help="Live backend host")
@click.option("--live-port", type=int, default=10008, show_default=True,
              help="Live backend port")
@click.option("--live-timeout", type=float, default=20.0, show_default=True,
              help="Live backend socket timeout in seconds")
@click.option("--dry-run", "dry_run", is_flag=True, default=False,
              help="Run command without saving changes to disk")
@click.pass_context
def cli(ctx, use_json, project_path, backend, live_host, live_port, live_timeout, dry_run):
    """GIMP CLI — Stateful image editing from the command line.

    Run without a subcommand to enter interactive REPL mode.
    """
    global _json_output, _backend, _live_host, _live_port, _live_timeout
    _json_output = use_json
    _live_host = live_host
    _live_port = live_port
    _live_timeout = live_timeout
    if backend == "auto":
        _backend = "live" if _live_backend_available() else "sidecar"
    else:
        _backend = backend

    if project_path and not use_live_backend():
        sess = get_session()
        if not sess.has_project():
            proj = proj_mod.open_project(project_path)
            sess.set_project(proj, project_path)

    if ctx.invoked_subcommand is None:
        ctx.invoke(repl, project_path=None)


@cli.result_callback()
def auto_save_on_exit(result, use_json, project_path, dry_run, **kwargs):
    """Auto-save project after one-shot commands if state was modified."""
    if _repl_mode:
        return
    if dry_run:
        return
    sess = get_session()
    if sess.has_project() and sess._modified and sess.project_path:
        try:
            sess.save_session()
        except Exception as e:
            click.echo(f"Warning: Auto-save failed: {e}", err=True)


# ── Project Commands ─────────────────────────────────────────────
@cli.group()
def project():
    """Project management commands."""
    pass


@project.command("new")
@click.option("--width", "-w", type=int, default=1920, help="Canvas width")
@click.option("--height", "-h", type=int, default=1080, help="Canvas height")
@click.option("--mode", type=click.Choice(["RGB", "RGBA", "L", "LA"]), default="RGB")
@click.option("--background", "-bg", default="#ffffff", help="Background color")
@click.option("--dpi", type=int, default=72, help="Resolution in DPI")
@click.option("--name", "-n", default="untitled", help="Project name")
@click.option("--profile", "-p", type=str, default=None, help="Canvas profile")
@click.option("--output", "-o", type=str, default=None, help="Save path")
@handle_error
def project_new(width, height, mode, background, dpi, name, profile, output):
    """Create a new project."""
    proj = proj_mod.create_project(
        width=width, height=height, color_mode=mode,
        background=background, dpi=dpi, name=name, profile=profile,
    )
    sess = get_session()
    sess.set_project(proj, output)
    if output:
        proj_mod.save_project(proj, output)
    output_data = proj_mod.get_project_info(proj)
    globals()["output"](output_data, f"Created project: {name}")


@project.command("open")
@click.argument("path")
@handle_error
def project_open(path):
    """Open an existing project."""
    if use_live_backend():
        output(live_request("project.open", {"path": path}), f"Opened live image: {path}")
        return
    proj = proj_mod.open_project(path)
    sess = get_session()
    sess.set_project(proj, path)
    info = proj_mod.get_project_info(proj)
    output(info, f"Opened: {path}")


@project.command("save")
@click.argument("path", required=False)
@handle_error
def project_save(path):
    """Save the current project."""
    if use_live_backend():
        output(live_request("project.save", {"path": path}), "Saved live image")
        return
    sess = get_session()
    saved = sess.save_session(path)
    output({"saved": saved}, f"Saved to: {saved}")


@project.command("info")
@handle_error
def project_info():
    """Show project information."""
    if use_live_backend():
        output(live_request("project.info"))
        return
    sess = get_session()
    info = proj_mod.get_project_info(sess.get_project())
    output(info)


@project.command("profiles")
@handle_error
def project_profiles():
    """List available canvas profiles."""
    profiles = proj_mod.list_profiles()
    output(profiles, "Available profiles:")


@project.command("json")
@handle_error
def project_json():
    """Print raw project JSON."""
    sess = get_session()
    click.echo(json.dumps(sess.get_project(), indent=2, default=str))


# ── Layer Commands ───────────────────────────────────────────────
@cli.group()
def layer():
    """Layer management commands."""
    pass


@layer.command("new")
@click.option("--name", "-n", default="New Layer", help="Layer name")
@click.option("--type", "layer_type", type=click.Choice(["image", "text", "solid"]),
              default="image", help="Layer type")
@click.option("--width", "-w", type=int, default=None, help="Layer width")
@click.option("--height", "-h", type=int, default=None, help="Layer height")
@click.option("--fill", default="transparent", help="Fill: transparent, white, black, or hex")
@click.option("--opacity", type=float, default=1.0, help="Layer opacity 0.0-1.0")
@click.option("--mode", default="normal", help="Blend mode")
@click.option("--position", "-p", type=int, default=None, help="Stack position (0=top)")
@handle_error
def layer_new(name, layer_type, width, height, fill, opacity, mode, position):
    """Create a new blank layer."""
    if use_live_backend():
        result = live_request("layer.new", {
            "name": name,
            "type": layer_type,
            "width": width,
            "height": height,
            "fill": fill,
            "opacity": opacity,
            "mode": mode,
            "position": position,
        })
        output(result, f"Added live layer: {name}")
        return
    sess = get_session()
    sess.snapshot(f"Add layer: {name}")
    proj = sess.get_project()
    layer = layer_mod.add_layer(
        proj, name=name, layer_type=layer_type, width=width, height=height,
        fill=fill, opacity=opacity, blend_mode=mode, position=position,
    )
    output(layer, f"Added layer: {name}")


@layer.command("add-from-file")
@click.argument("path")
@click.option("--name", "-n", default=None, help="Layer name")
@click.option("--position", "-p", type=int, default=None, help="Stack position")
@click.option("--opacity", type=float, default=1.0, help="Layer opacity")
@click.option("--mode", default="normal", help="Blend mode")
@handle_error
def layer_add_from_file(path, name, position, opacity, mode):
    """Add a layer from an image file."""
    if use_live_backend():
        output(
            live_request(
                "layer.add_from_file",
                {"path": path, "name": name, "position": position, "opacity": opacity, "mode": mode},
            ),
            f"Added live layer from: {path}",
        )
        return
    sess = get_session()
    sess.snapshot(f"Add layer from: {path}")
    proj = sess.get_project()
    layer = layer_mod.add_from_file(
        proj, path=path, name=name, position=position,
        opacity=opacity, blend_mode=mode,
    )
    output(layer, f"Added layer from: {path}")


@layer.command("list")
@handle_error
def layer_list():
    """List all layers."""
    if use_live_backend():
        output(live_request("layer.list"), "Live layers (top to bottom):")
        return
    sess = get_session()
    layers = layer_mod.list_layers(sess.get_project())
    output(layers, "Layers (top to bottom):")


@layer.command("remove")
@click.argument("index", type=int)
@handle_error
def layer_remove(index):
    """Remove a layer by index."""
    if use_live_backend():
        output(live_request("layer.remove", {"index": index}), f"Removed live layer {index}")
        return
    sess = get_session()
    sess.snapshot(f"Remove layer {index}")
    removed = layer_mod.remove_layer(sess.get_project(), index)
    output(removed, f"Removed layer {index}: {removed.get('name', '')}")


@layer.command("duplicate")
@click.argument("index", type=int)
@handle_error
def layer_duplicate(index):
    """Duplicate a layer."""
    if use_live_backend():
        output(live_request("layer.duplicate", {"index": index}), f"Duplicated live layer {index}")
        return
    sess = get_session()
    sess.snapshot(f"Duplicate layer {index}")
    dup = layer_mod.duplicate_layer(sess.get_project(), index)
    output(dup, f"Duplicated layer {index}")


@layer.command("move")
@click.argument("index", type=int)
@click.option("--to", type=int, required=True, help="Target position")
@handle_error
def layer_move(index, to):
    """Move a layer to a new position."""
    if use_live_backend():
        output(live_request("layer.move", {"index": index, "to": to}), f"Moved live layer {index} to {to}")
        return
    sess = get_session()
    sess.snapshot(f"Move layer {index} to {to}")
    layer_mod.move_layer(sess.get_project(), index, to)
    output({"moved": index, "to": to}, f"Moved layer {index} to position {to}")


@layer.command("set", context_settings={"ignore_unknown_options": True, "allow_extra_args": True})
@click.pass_context
@click.argument("index", type=int)
@click.argument("prop")
@click.argument("value", required=False)
@handle_error
def layer_set(ctx, index, prop, value):
    """Set a layer property (name, opacity, visible, mode, offset_x, offset_y)."""
    if value is None:
        if not ctx.args:
            raise ValueError("Missing layer property value")
        value = ctx.args[0]
    elif ctx.args:
        value = " ".join([value] + ctx.args)
    if use_live_backend():
        output(
            live_request("layer.set", {"index": index, "prop": prop, "value": value}),
            f"Set live layer {index} {prop} = {value}",
        )
        return
    sess = get_session()
    sess.snapshot(f"Set layer {index} {prop}={value}")
    layer_mod.set_layer_property(sess.get_project(), index, prop, value)
    output({"layer": index, "property": prop, "value": value},
           f"Set layer {index} {prop} = {value}")


@layer.command("flatten")
@handle_error
def layer_flatten():
    """Flatten all visible layers."""
    if use_live_backend():
        output(live_request("layer.flatten"), "Flattened live image")
        return
    sess = get_session()
    sess.snapshot("Flatten layers")
    layer_mod.flatten_layers(sess.get_project())
    output({"status": "flatten_pending"}, "Layers marked for flattening (applied on export)")


@layer.command("merge-down")
@click.argument("index", type=int)
@handle_error
def layer_merge_down(index):
    """Merge a layer with the one below it."""
    if use_live_backend():
        output(live_request("layer.merge_down", {"index": index}), f"Merged live layer {index} down")
        return
    sess = get_session()
    sess.snapshot(f"Merge down layer {index}")
    layer_mod.merge_down(sess.get_project(), index)
    output({"status": "merge_pending", "layer": index},
           f"Layer {index} marked for merge-down (applied on export)")


# ── Canvas Commands ──────────────────────────────────────────────
@cli.group()
def canvas():
    """Canvas operations."""
    pass


@canvas.command("info")
@handle_error
def canvas_info():
    """Show canvas information."""
    if use_live_backend():
        output(live_request("canvas.info"))
        return
    sess = get_session()
    info = canvas_mod.get_canvas_info(sess.get_project())
    output(info)


@canvas.command("resize")
@click.option("--width", "-w", type=int, required=True)
@click.option("--height", "-h", type=int, required=True)
@click.option("--anchor", default="center",
              help="Anchor: center, top-left, top-right, bottom-left, bottom-right, top, bottom, left, right")
@handle_error
def canvas_resize(width, height, anchor):
    """Resize the canvas (without scaling content)."""
    if use_live_backend():
        output(live_request("canvas.resize", {"width": width, "height": height, "anchor": anchor}), f"Resized live canvas to {width}x{height}")
        return
    sess = get_session()
    sess.snapshot(f"Resize canvas to {width}x{height}")
    result = canvas_mod.resize_canvas(sess.get_project(), width, height, anchor)
    output(result, f"Canvas resized to {width}x{height}")


@canvas.command("scale")
@click.option("--width", "-w", type=int, required=True)
@click.option("--height", "-h", type=int, required=True)
@click.option("--resample", default="lanczos",
              type=click.Choice(["nearest", "bilinear", "bicubic", "lanczos"]))
@handle_error
def canvas_scale(width, height, resample):
    """Scale the canvas and all content proportionally."""
    if use_live_backend():
        output(live_request("canvas.scale", {"width": width, "height": height, "resample": resample}), f"Scaled live canvas to {width}x{height}")
        return
    sess = get_session()
    sess.snapshot(f"Scale canvas to {width}x{height}")
    result = canvas_mod.scale_canvas(sess.get_project(), width, height, resample)
    output(result, f"Canvas scaled to {width}x{height}")


@canvas.command("crop")
@click.option("--left", "-l", type=int, required=True)
@click.option("--top", "-t", type=int, required=True)
@click.option("--right", "-r", type=int, required=True)
@click.option("--bottom", "-b", type=int, required=True)
@handle_error
def canvas_crop(left, top, right, bottom):
    """Crop the canvas to a rectangle."""
    if use_live_backend():
        output(live_request("canvas.crop", {"left": left, "top": top, "right": right, "bottom": bottom}), "Cropped live canvas")
        return
    sess = get_session()
    sess.snapshot(f"Crop canvas ({left},{top})-({right},{bottom})")
    result = canvas_mod.crop_canvas(sess.get_project(), left, top, right, bottom)
    output(result, "Canvas cropped")


@canvas.command("mode")
@click.argument("mode", type=click.Choice(["RGB", "RGBA", "L", "LA", "CMYK", "P"]))
@handle_error
def canvas_mode(mode):
    """Set the canvas color mode."""
    if use_live_backend():
        output(live_request("canvas.mode", {"mode": mode}), f"Changed live canvas mode to {mode}")
        return
    sess = get_session()
    sess.snapshot(f"Change mode to {mode}")
    result = canvas_mod.set_mode(sess.get_project(), mode)
    output(result, f"Canvas mode changed to {mode}")


@canvas.command("dpi")
@click.argument("dpi", type=int)
@handle_error
def canvas_dpi(dpi):
    """Set the canvas DPI."""
    if use_live_backend():
        output(live_request("canvas.dpi", {"dpi": dpi}), f"Set live DPI to {dpi}")
        return
    sess = get_session()
    result = canvas_mod.set_dpi(sess.get_project(), dpi)
    output(result, f"DPI set to {dpi}")


# ── Filter Commands ──────────────────────────────────────────────
@cli.group("filter")
def filter_group():
    """Filter management commands."""
    pass


@filter_group.command("list-available")
@click.option("--category", "-c", type=str, default=None,
              help="Filter by category: adjustment, blur, stylize, transform")
@handle_error
def filter_list_available(category):
    """List all available filters."""
    filters = filt_mod.list_available(category)
    output(filters, "Available filters:")


@filter_group.command("info")
@click.argument("name")
@handle_error
def filter_info(name):
    """Show details about a filter."""
    info = filt_mod.get_filter_info(name)
    output(info)


@filter_group.command("add")
@click.argument("name")
@click.option("--layer", "-l", "layer_index", type=int, default=0, help="Layer index")
@click.option("--param", "-p", multiple=True, help="Parameter: key=value")
@handle_error
def filter_add(name, layer_index, param):
    """Add a filter to a layer."""
    params = {}
    for p in param:
        if "=" not in p:
            raise ValueError(f"Invalid param format: '{p}'. Use key=value.")
        k, v = p.split("=", 1)
        try:
            v = float(v) if "." in v else int(v)
        except ValueError:
            pass
        params[k] = v

    if use_live_backend():
        output(
            live_request("filter.add", {"name": name, "layer": layer_index, "params": params}),
            f"Added live filter: {name}",
        )
        return
    sess = get_session()
    sess.snapshot(f"Add filter {name} to layer {layer_index}")
    result = filt_mod.add_filter(sess.get_project(), name, layer_index, params)
    output(result, f"Added filter: {name}")


@filter_group.command("remove")
@click.argument("filter_index", type=int)
@click.option("--layer", "-l", "layer_index", type=int, default=0)
@handle_error
def filter_remove(filter_index, layer_index):
    """Remove a filter by index."""
    if use_live_backend():
        output(live_request("filter.remove", {"filter_index": filter_index, "layer": layer_index}))
        return
    sess = get_session()
    sess.snapshot(f"Remove filter {filter_index} from layer {layer_index}")
    result = filt_mod.remove_filter(sess.get_project(), filter_index, layer_index)
    output(result, f"Removed filter {filter_index}")


@filter_group.command("set")
@click.argument("filter_index", type=int)
@click.argument("param")
@click.argument("value")
@click.option("--layer", "-l", "layer_index", type=int, default=0)
@handle_error
def filter_set(filter_index, param, value, layer_index):
    """Set a filter parameter."""
    try:
        value = float(value) if "." in str(value) else int(value)
    except ValueError:
        pass
    if use_live_backend():
        output(live_request("filter.set", {"filter_index": filter_index, "param": param, "value": value, "layer": layer_index}))
        return
    sess = get_session()
    sess.snapshot(f"Set filter {filter_index} {param}={value}")
    filt_mod.set_filter_param(sess.get_project(), filter_index, param, value, layer_index)
    output({"filter": filter_index, "param": param, "value": value},
           f"Set filter {filter_index} {param} = {value}")


@filter_group.command("list")
@click.option("--layer", "-l", "layer_index", type=int, default=0)
@handle_error
def filter_list(layer_index):
    """List filters on a layer."""
    if use_live_backend():
        output(live_request("filter.list", {"layer": layer_index}), f"Live filters on layer {layer_index}:")
        return
    sess = get_session()
    filters = filt_mod.list_filters(sess.get_project(), layer_index)
    output(filters, f"Filters on layer {layer_index}:")


# ── Media Commands ───────────────────────────────────────────────
@cli.group()
def media():
    """Media file operations."""
    pass


@media.command("probe")
@click.argument("path")
@handle_error
def media_probe(path):
    """Analyze an image file."""
    info = media_mod.probe_image(path)
    output(info)


@media.command("list")
@handle_error
def media_list():
    """List media files referenced in the project."""
    sess = get_session()
    media = media_mod.list_media_in_project(sess.get_project())
    output(media, "Referenced media files:")


@media.command("check")
@handle_error
def media_check():
    """Check that all referenced media files exist."""
    sess = get_session()
    result = media_mod.check_media(sess.get_project())
    output(result)


@media.command("histogram")
@click.argument("path")
@handle_error
def media_histogram(path):
    """Show histogram analysis of an image."""
    result = media_mod.get_image_histogram(path)
    output(result)


# ── Export Commands ──────────────────────────────────────────────
@cli.group("export")
def export_group():
    """Export/render commands."""
    pass


@export_group.command("presets")
@handle_error
def export_presets():
    """List export presets."""
    presets = export_mod.list_presets()
    output(presets, "Export presets:")


@export_group.command("preset-info")
@click.argument("name")
@handle_error
def export_preset_info(name):
    """Show preset details."""
    info = export_mod.get_preset_info(name)
    output(info)


@export_group.command("render")
@click.argument("output_path")
@click.option("--preset", "-p", default="png", help="Export preset")
@click.option("--overwrite", is_flag=True, help="Overwrite existing file")
@click.option("--quality", "-q", type=int, default=None, help="Quality override")
@click.option("--format", "fmt", type=str, default=None, help="Format override")
@handle_error
def export_render(output_path, preset, overwrite, quality, fmt):
    """Render the project to an image file."""
    if use_live_backend():
        result = live_request("export.render", {
            "output_path": output_path,
            "preset": preset,
            "overwrite": overwrite,
            "quality": quality,
            "format": fmt,
        })
        output(result, f"Rendered live GIMP image to: {output_path}")
        return
    sess = get_session()
    result = export_mod.render(
        sess.get_project(), output_path,
        preset=preset, overwrite=overwrite,
        quality=quality, format_override=fmt,
    )
    output(result, f"Rendered to: {output_path}")


# ── Session Commands ─────────────────────────────────────────────
@cli.group()
def session():
    """Session management commands."""
    pass


@session.command("status")
@handle_error
def session_status():
    """Show session status."""
    if use_live_backend():
        output(live_request("session.status"))
        return
    sess = get_session()
    output(sess.status())


@session.command("undo")
@handle_error
def session_undo():
    """Undo the last operation."""
    if use_live_backend():
        output(live_request("session.undo"), "Undone live operation")
        return
    sess = get_session()
    desc = sess.undo()
    output({"undone": desc}, f"Undone: {desc}")


@session.command("redo")
@handle_error
def session_redo():
    """Redo the last undone operation."""
    if use_live_backend():
        output(live_request("session.redo"), "Redone live operation")
        return
    sess = get_session()
    desc = sess.redo()
    output({"redone": desc}, f"Redone: {desc}")


@session.command("history")
@handle_error
def session_history():
    """Show undo history."""
    if use_live_backend():
        output(live_request("session.history"), "Live undo history:")
        return
    sess = get_session()
    history = sess.list_history()
    output(history, "Undo history:")


# ── Live Backend Management ──────────────────────────────────────
@cli.group()
def live():
    """Live GIMP backend management commands."""
    pass


@live.command("status")
@handle_error
def live_status():
    """Check whether the live GIMP backend socket is reachable."""
    output(live_request("session.status"))


@live.command("plugin-path")
@handle_error
def live_plugin_path():
    """Print the bundled live GIMP plug-in source path."""
    output({"plugin_path": str(plugin_source_path())})


@live.command("install-plugin")
@click.option("--target-dir", default=None, help="GIMP plug-in target directory")
@handle_error
def live_install_plugin(target_dir):
    """Install the bundled live backend plug-in into a GIMP plug-ins directory."""
    result = install_plugin(target_dir)
    output(result, f"Installed live backend plug-in to: {result['target']}")


# ── Draw Commands ────────────────────────────────────────────────
@cli.group()
def draw():
    """Drawing operations (applied at render time)."""
    pass


@draw.command("text")
@click.option("--layer", "-l", "layer_index", type=int, default=0)
@click.option("--text", "-t", required=True, help="Text to draw")
@click.option("--x", type=int, default=0, help="X position")
@click.option("--y", type=int, default=0, help="Y position")
@click.option("--font", default="Arial", help="Font name")
@click.option("--size", type=int, default=24, help="Font size")
@click.option("--color", default="#000000", help="Text color (hex)")
@handle_error
def draw_text(layer_index, text, x, y, font, size, color):
    """Draw text on a layer as a persisted draw operation."""
    if use_live_backend():
        output(
            live_request("draw.text", {
                "layer": layer_index,
                "text": text,
                "x": x,
                "y": y,
                "font": font,
                "size": size,
                "color": color,
            }),
            f"Drew live text on layer {layer_index}",
        )
        return
    sess = get_session()
    sess.snapshot(f"Draw text on layer {layer_index}")
    proj = sess.get_project()
    layers = proj.get("layers", [])
    if layer_index < 0 or layer_index >= len(layers):
        raise IndexError(f"Layer index {layer_index} out of range")
    layer = layers[layer_index]
    layer.setdefault("draw_ops", []).append({
        "type": "text",
        "text": text,
        "x": x,
        "y": y,
        "font": font,
        "size": size,
        "color": color,
    })
    output({"layer": layer_index, "text": text}, f"Drew text on layer {layer_index}")


@draw.command("rect")
@click.option("--layer", "-l", "layer_index", type=int, default=0)
@click.option("--x1", type=int, required=True)
@click.option("--y1", type=int, required=True)
@click.option("--x2", type=int, required=True)
@click.option("--y2", type=int, required=True)
@click.option("--fill", default=None, help="Fill color (hex)")
@click.option("--outline", default=None, help="Outline color (hex)")
@click.option("--width", "line_width", type=int, default=1, help="Outline width")
@handle_error
def draw_rect(layer_index, x1, y1, x2, y2, fill, outline, line_width):
    """Draw a rectangle (stored as drawing operation)."""
    if use_live_backend():
        output(
            live_request("draw.rect", {
                "layer": layer_index,
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2,
                "fill": fill,
                "outline": outline,
                "width": line_width,
            }),
            f"Drew live rectangle on layer {layer_index}",
        )
        return
    sess = get_session()
    sess.snapshot(f"Draw rect on layer {layer_index}")
    proj = sess.get_project()
    layers = proj.get("layers", [])
    if layer_index < 0 or layer_index >= len(layers):
        raise IndexError(f"Layer index {layer_index} out of range")
    layer = layers[layer_index]
    if "draw_ops" not in layer:
        layer["draw_ops"] = []
    layer["draw_ops"].append({
        "type": "rect",
        "x1": x1, "y1": y1, "x2": x2, "y2": y2,
        "fill": fill, "outline": outline, "width": line_width,
    })
    output({"layer": layer_index, "shape": "rect", "coords": f"({x1},{y1})-({x2},{y2})"},
           f"Drew rectangle on layer {layer_index}")


# ── REPL ─────────────────────────────────────────────────────────
@cli.command()
@click.option("--project", "project_path", type=str, default=None)
@handle_error
def repl(project_path):
    """Start interactive REPL session."""
    from cli_anything.gimp.utils.repl_skin import ReplSkin

    global _repl_mode
    _repl_mode = True

    skin = ReplSkin("gimp", version="1.0.0")

    if project_path:
        sess = get_session()
        proj = proj_mod.open_project(project_path)
        sess.set_project(proj, project_path)

    skin.print_banner()

    pt_session = skin.create_prompt_session()

    _repl_commands = {
        "project":  "new|open|save|info|profiles|json",
        "layer":    "new|add-from-file|list|remove|duplicate|move|set|flatten|merge-down",
        "canvas":   "info|resize|scale|crop|mode|dpi",
        "filter":   "list-available|info|add|remove|set|list",
        "media":    "probe|list|check|histogram",
        "export":   "presets|preset-info|render",
        "draw":     "text|rect",
        "session":  "status|undo|redo|history",
        "help":     "Show this help",
        "quit":     "Exit REPL",
    }

    while True:
        try:
            # Determine project name for prompt
            try:
                sess = get_session()
                proj_name = ""
                if sess.has_project():
                    p = sess.get_project()
                    proj_name = p.get("name", "") if isinstance(p, dict) else ""
            except Exception:
                proj_name = ""

            line = skin.get_input(pt_session, project_name=proj_name, modified=False)
            if not line:
                continue
            if line.lower() in ("quit", "exit", "q"):
                skin.print_goodbye()
                break
            if line.lower() == "help":
                skin.help(_repl_commands)
                continue

            # Parse and execute command (shlex handles quoted strings with spaces)
            try:
                args = shlex.split(line)
            except ValueError:
                args = line.split()
            try:
                cli.main(args, standalone_mode=False)
            except SystemExit:
                pass
            except click.exceptions.UsageError as e:
                skin.warning(f"Usage error: {e}")
            except Exception as e:
                skin.error(f"{e}")

        except (EOFError, KeyboardInterrupt):
            skin.print_goodbye()
            break

    _repl_mode = False


# ── Entry Point ──────────────────────────────────────────────────
def main():
    cli()


if __name__ == "__main__":
    main()
