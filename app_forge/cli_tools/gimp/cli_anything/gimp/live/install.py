"""Installation helpers for the live GIMP plug-in."""

from __future__ import annotations

import os
import stat
from pathlib import Path


def plugin_source_path() -> Path:
    return Path(__file__).with_name("plugin.py")


def default_plugin_dir() -> Path:
    override = os.environ.get("GIMP_PLUGINS_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "GIMP" / "3.0" / "plug-ins" / "cli-anything-live"


def install_plugin(target_dir: str | os.PathLike[str] | None = None) -> dict[str, str]:
    source = plugin_source_path()
    package_root = source.parents[3]
    directory = Path(target_dir).expanduser() if target_dir else default_plugin_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "cli_anything_live.py"
    target.write_text(
        "\n".join(
            [
                "#!/usr/bin/env python3",
                '"""GIMP plug-in wrapper for cli-anything-gimp live backend."""',
                "import os",
                "import sys",
                f"sys.path.insert(0, {str(package_root)!r})",
                f"os.environ.setdefault('CLI_ANYTHING_GIMP_PYTHONPATH', {str(package_root)!r})",
                "from cli_anything.gimp.live.plugin import *",
                "",
            ]
        ),
        encoding="utf-8",
    )
    mode = target.stat().st_mode
    target.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return {
        "source": str(source),
        "target": str(target),
        "plugin_dir": str(directory),
        "pythonpath": str(package_root),
        "procedure": "python-fu-cli-anything-live-server",
    }
