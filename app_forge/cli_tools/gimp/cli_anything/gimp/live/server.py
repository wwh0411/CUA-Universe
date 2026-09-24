"""Socket server intended to run inside the GIMP GUI Python environment.

This module is deliberately small and dependency-light.  It exposes a
line-delimited JSON-RPC server on localhost and maps CLI commands to GIMP PDB
operations when the GIMP Python bindings are available.

Run inside GIMP's Python environment, for example from a startup plug-in:

    from cli_anything.gimp.live.server import serve_forever
    serve_forever()

The first implementation focuses on the commands most used by OSWorld GIMP
rollouts.  Unsupported operations return structured errors instead of silently
falling back to the sidecar backend.
"""

from __future__ import annotations

import json
import socket
import socketserver
import threading
import traceback
from dataclasses import dataclass
from typing import Any, Callable


class LiveGimpError(RuntimeError):
    """Raised for live backend command failures."""


def _try_import_gimp() -> tuple[Any | None, Any | None]:
    try:
        import gi  # type: ignore

        gi.require_version("Gimp", "3.0")
        from gi.repository import Gimp, Gio  # type: ignore

        return Gimp, Gio
    except Exception:
        return None, None


@dataclass
class LiveGimpState:
    gimp: Any | None = None
    gio: Any | None = None

    @classmethod
    def from_environment(cls) -> "LiveGimpState":
        gimp, gio = _try_import_gimp()
        return cls(gimp=gimp, gio=gio)

    def require_gimp(self) -> Any:
        if self.gimp is None:
            raise LiveGimpError(
                "GIMP Python bindings are unavailable. Start this server from inside GIMP."
            )
        return self.gimp

    def active_image(self) -> Any:
        gimp = self.require_gimp()
        image = None
        if hasattr(gimp, "context_get_image"):
            image = gimp.context_get_image()
        if image is None and hasattr(gimp, "list_images"):
            images = gimp.list_images()
            image = images[0] if images else None
        if image is None:
            raise LiveGimpError("No active GIMP image is available")
        return image

    def layers(self, image: Any | None = None) -> list[Any]:
        image = image or self.active_image()
        if hasattr(image, "list_layers"):
            return list(image.list_layers())
        if hasattr(image, "get_layers"):
            return list(image.get_layers())
        raise LiveGimpError("Cannot list layers for active GIMP image")

    def layer_by_index(self, index: int) -> Any:
        layers = self.layers()
        if index < 0 or index >= len(layers):
            raise LiveGimpError(f"Layer index {index} out of range")
        return layers[index]


class LiveGimpCommands:
    def __init__(self, state: LiveGimpState):
        self.state = state
        self.handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            "session.status": self.session_status,
            "canvas.info": self.canvas_info,
            "layer.list": self.layer_list,
            "layer.new": self.layer_new,
            "layer.set": self.layer_set,
            "layer.duplicate": self.layer_duplicate,
            "layer.remove": self.layer_remove,
            "draw.rect": self.draw_rect,
            "draw.text": self.draw_text,
            "filter.add": self.filter_add,
            "export.render": self.export_render,
        }

    def dispatch(self, method: str, params: dict[str, Any]) -> Any:
        handler = self.handlers.get(method)
        if handler is None:
            raise LiveGimpError(f"Unsupported live GIMP method: {method}")
        return handler(params)

    def session_status(self, params: dict[str, Any]) -> dict[str, Any]:
        image = None
        try:
            image = self.state.active_image()
        except LiveGimpError:
            pass
        return {
            "backend": "live",
            "gimp_bindings": self.state.gimp is not None,
            "has_active_image": image is not None,
        }

    def canvas_info(self, params: dict[str, Any]) -> dict[str, Any]:
        image = self.state.active_image()
        width = image.get_width() if hasattr(image, "get_width") else None
        height = image.get_height() if hasattr(image, "get_height") else None
        return {
            "width": width,
            "height": height,
            "layer_count": len(self.state.layers(image)),
        }

    def layer_list(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        result = []
        for i, layer in enumerate(self.state.layers()):
            name = layer.get_name() if hasattr(layer, "get_name") else f"Layer {i}"
            visible = layer.get_visible() if hasattr(layer, "get_visible") else True
            opacity = layer.get_opacity() if hasattr(layer, "get_opacity") else None
            result.append({
                "index": i,
                "name": name,
                "visible": bool(visible),
                "opacity": opacity,
            })
        return result

    def layer_new(self, params: dict[str, Any]) -> dict[str, Any]:
        gimp = self.state.require_gimp()
        image = self.state.active_image()
        width = int(params.get("width") or image.get_width())
        height = int(params.get("height") or image.get_height())
        name = str(params.get("name") or "New Layer")
        opacity = float(params.get("opacity", 1.0)) * 100.0
        layer_type = getattr(gimp, "ImageType", None)
        image_type = layer_type.RGBA_IMAGE if layer_type else 1
        layer = gimp.Layer.new(image, name, width, height, image_type, opacity, 0)
        image.insert_layer(layer, None, int(params.get("position") or 0))
        self._flush()
        return {"index": 0, "name": name, "width": width, "height": height}

    def layer_set(self, params: dict[str, Any]) -> dict[str, Any]:
        layer = self.state.layer_by_index(int(params["index"]))
        prop = params["prop"]
        value = params["value"]
        if prop == "name" and hasattr(layer, "set_name"):
            layer.set_name(str(value))
        elif prop == "opacity" and hasattr(layer, "set_opacity"):
            layer.set_opacity(float(value) * 100.0)
        elif prop == "visible" and hasattr(layer, "set_visible"):
            layer.set_visible(str(value).lower() in ("true", "1", "yes"))
        elif prop in ("offset_x", "offset_y"):
            x, y = layer.get_offsets() if hasattr(layer, "get_offsets") else (0, 0)
            if prop == "offset_x":
                x = int(value)
            else:
                y = int(value)
            if hasattr(layer, "set_offsets"):
                layer.set_offsets(x, y)
            else:
                raise LiveGimpError("Layer offsets are not writable in this GIMP binding")
        else:
            raise LiveGimpError(f"Unsupported live layer property: {prop}")
        self._flush()
        return {"layer": int(params["index"]), "property": prop, "value": value}

    def layer_duplicate(self, params: dict[str, Any]) -> dict[str, Any]:
        image = self.state.active_image()
        layer = self.state.layer_by_index(int(params["index"]))
        if not hasattr(layer, "copy"):
            raise LiveGimpError("Layer duplicate is unavailable in this GIMP binding")
        dup = layer.copy()
        image.insert_layer(dup, None, int(params["index"]))
        self._flush()
        return {"duplicated": int(params["index"])}

    def layer_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        image = self.state.active_image()
        layer = self.state.layer_by_index(int(params["index"]))
        image.remove_layer(layer)
        self._flush()
        return {"removed": int(params["index"])}

    def draw_rect(self, params: dict[str, Any]) -> dict[str, Any]:
        gimp = self.state.require_gimp()
        image = self.state.active_image()
        layer = self.state.layer_by_index(int(params.get("layer", 0)))
        fill = params.get("fill")
        if not fill:
            raise LiveGimpError("draw.rect requires --fill in live mode")
        x1, y1, x2, y2 = (int(params[k]) for k in ("x1", "y1", "x2", "y2"))
        self._set_foreground(fill)
        image.select_rectangle(0, min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))
        if hasattr(gimp, "edit_fill"):
            gimp.edit_fill(layer, 0)
        elif hasattr(layer, "edit_fill"):
            layer.edit_fill(0)
        else:
            raise LiveGimpError("No fill API is available for draw.rect")
        if hasattr(image, "select_none"):
            image.select_none()
        self._flush()
        return {"layer": int(params.get("layer", 0)), "shape": "rect"}

    def draw_text(self, params: dict[str, Any]) -> dict[str, Any]:
        gimp = self.state.require_gimp()
        image = self.state.active_image()
        text = str(params["text"])
        x, y = int(params.get("x", 0)), int(params.get("y", 0))
        size = int(params.get("size", 24))
        font = str(params.get("font") or "Sans")
        color = str(params.get("color") or "#000000")
        self._set_foreground(color)
        if not hasattr(gimp, "text_fontname"):
            raise LiveGimpError("Text PDB API is unavailable in this GIMP binding")
        layer = gimp.text_fontname(image, None, x, y, text, 0, True, size, 0, font)
        self._flush()
        return {"text": text, "layer": getattr(layer, "get_name", lambda: "Text")()}

    def filter_add(self, params: dict[str, Any]) -> dict[str, Any]:
        name = str(params["name"])
        if name != "gaussian_blur":
            raise LiveGimpError(f"Unsupported live filter: {name}")
        gimp = self.state.require_gimp()
        image = self.state.active_image()
        layer = self.state.layer_by_index(int(params.get("layer", 0)))
        radius = float((params.get("params") or {}).get("radius", 2.0))
        if hasattr(gimp, "plug_in_gauss"):
            gimp.plug_in_gauss(image, layer, radius, radius, 0)
        else:
            raise LiveGimpError("Gaussian blur PDB API is unavailable")
        self._flush()
        return {"filter": name, "layer": int(params.get("layer", 0)), "radius": radius}

    def export_render(self, params: dict[str, Any]) -> dict[str, Any]:
        gimp = self.state.require_gimp()
        gio = self.state.gio
        image = self.state.active_image()
        path = str(params["output_path"])
        if gio is None:
            raise LiveGimpError("Gio bindings are unavailable; cannot export")
        file_obj = gio.File.new_for_path(path)
        if hasattr(gimp, "file_save"):
            drawable = self.state.layers(image)[0]
            gimp.file_save(1, image, drawable, file_obj)
        else:
            raise LiveGimpError("GIMP file_save API is unavailable")
        self._flush()
        return {"output": path, "method": "gimp-live"}

    def _set_foreground(self, color: str) -> None:
        gimp = self.state.require_gimp()
        if hasattr(gimp, "context_set_foreground"):
            # GIMP 3 uses Gegl.Color in many builds.  Accepting a CSS string here
            # works in common PyGObject builds; otherwise the caller gets an error.
            gimp.context_set_foreground(color)
        else:
            raise LiveGimpError("Cannot set foreground color in this GIMP binding")

    def _flush(self) -> None:
        gimp = self.state.gimp
        if gimp is not None and hasattr(gimp, "displays_flush"):
            gimp.displays_flush()


class _RequestHandler(socketserver.StreamRequestHandler):
    commands: LiveGimpCommands

    def handle(self) -> None:
        line = self.rfile.readline()
        try:
            request = json.loads(line.decode("utf-8"))
            result = self.commands.dispatch(
                str(request.get("method")),
                dict(request.get("params") or {}),
            )
            response = {"jsonrpc": "2.0", "id": request.get("id"), "result": result}
        except Exception as exc:
            response = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "type": type(exc).__name__,
                    "message": str(exc),
                    "traceback": traceback.format_exc(limit=5),
                },
            }
        self.wfile.write((json.dumps(response, default=str) + "\n").encode("utf-8"))


class ThreadingLiveServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], commands: LiveGimpCommands):
        handler = type("LiveGimpRequestHandler", (_RequestHandler,), {})
        handler.commands = commands
        super().__init__(server_address, handler)


def serve_forever(host: str = "127.0.0.1", port: int = 8765) -> None:
    commands = LiveGimpCommands(LiveGimpState.from_environment())
    with ThreadingLiveServer((host, port), commands) as server:
        server.serve_forever()


def start_background_server(host: str = "127.0.0.1", port: int = 8765) -> threading.Thread:
    thread = threading.Thread(target=serve_forever, args=(host, port), daemon=True)
    thread.start()
    return thread


if __name__ == "__main__":
    serve_forever()

