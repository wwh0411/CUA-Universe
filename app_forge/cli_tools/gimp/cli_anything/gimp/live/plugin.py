#!/usr/bin/env python3
"""GIMP plug-in entry point for the cli-anything live backend.

Install this file into a GIMP plug-ins directory and invoke the registered
procedure once per GUI session to start the background JSON-RPC server.
"""

from __future__ import annotations

import os
import sys


def _ensure_package_on_path() -> None:
    extra = os.environ.get("CLI_ANYTHING_GIMP_PYTHONPATH")
    if extra and extra not in sys.path:
        sys.path.insert(0, extra)


_ensure_package_on_path()

try:
    import gi  # type: ignore

    gi.require_version("Gimp", "3.0")
    gi.require_version("GimpUi", "3.0")
    from gi.repository import Gimp, GObject, GLib  # type: ignore
except Exception as exc:  # pragma: no cover - importable outside GIMP for packaging
    Gimp = None
    GObject = None
    GLib = None
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None


if Gimp is not None:

    class CliAnythingLiveServerPlugin(Gimp.PlugIn):
        def do_query_procedures(self):
            return ["python-fu-cli-anything-live-server"]

        def do_create_procedure(self, name):
            procedure = Gimp.Procedure.new(
                self,
                name,
                Gimp.PDBProcType.PLUGIN,
                self.run,
                None,
            )
            procedure.set_image_types("*")
            procedure.set_documentation(
                "Start the cli-anything live backend server",
                "Starts a localhost JSON-RPC server that lets cli-anything-gimp "
                "modify the active GIMP GUI image.",
                name,
            )
            procedure.set_menu_label("Start CLI-Anything Live Server")
            procedure.add_menu_path("<Image>/Filters/Development")
            return procedure

        def run(self, procedure, run_mode, image, drawables, config, run_data):
            from cli_anything.gimp.live.server import serve_forever

            host = os.environ.get("CLI_ANYTHING_GIMP_LIVE_HOST", "127.0.0.1")
            port = int(os.environ.get("CLI_ANYTHING_GIMP_LIVE_PORT", "8765"))
            serve_forever(host=host, port=port)
            return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())


    Gimp.main(CliAnythingLiveServerPlugin.__gtype__, sys.argv)

elif __name__ == "__main__":  # pragma: no cover
    raise SystemExit(f"This module must run inside GIMP Python: {_IMPORT_ERROR}")
