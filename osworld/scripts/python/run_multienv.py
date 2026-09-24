from __future__ import annotations
import argparse
import datetime
import json
import logging
import os
import copy
import shutil
import sys
import signal
import time
import inspect
from typing import List
from multiprocessing import Process, Manager
from multiprocessing import current_process

# Add project root to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import lib_run_single
from desktop_env.desktop_env import DesktopEnv
from mm_agents.agent import PromptAgent
from mm_agents.qwen import QwenAgent
from mm_agents.qwen.tool_loader import load_tools

# Global variables for signal handling
active_environments = []
processes = []
is_terminating = False

# import wandb

# load the environment variables from .env file
if os.path.exists(".env"):
    from dotenv import load_dotenv
    load_dotenv()

#  Logger Configs {{{ #
def config() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run end-to-end evaluation on the benchmark"
    )

    # environment config
    parser.add_argument("--path_to_vm", type=str, default=None)
    parser.add_argument(
        "--vm_secret_mount",
        action="append",
        default=None,
        help=(
            "Inject a local secret file into each VM as local_path:guest_path. "
            "Can be specified multiple times."
        ),
    )
    parser.add_argument(
        "--headless", action="store_true", help="Run in headless machine"
    )
    parser.add_argument(
        "--action_space", type=str, default="pyautogui", help="Action type"
    )
    parser.add_argument(
        "--observation_type",
        choices=["screenshot", "a11y_tree", "screenshot_a11y_tree", "som"],
        default="screenshot",
        help="Observation type",
    )
    parser.add_argument("--sleep_after_execution", type=float, default=0.0)
    parser.add_argument("--max_steps", type=int, default=15)

    # agent config
    parser.add_argument(
        "--agent",
        choices=["qwen", "prompt"],
        default="qwen",
        help="Agent implementation. qwen supports --mode CLI/GUI; prompt preserves the legacy PromptAgent path.",
    )
    parser.add_argument(
        "--mode",
        choices=["CLI", "GUI"],
        default="GUI",
        help="Qwen execution mode. CLI enables execute_cli plus GUI actions; GUI keeps the backup-style GUI-only action set.",
    )
    parser.add_argument("--max_trajectory_length", type=int, default=3)
    parser.add_argument("--history_n", type=int, default=100)
    parser.add_argument(
        "--coord",
        type=str,
        choices=["absolute", "relative"],
        default="relative",
        help="Coordinate system for Qwen outputs",
    )
    parser.add_argument("--add_thought_prefix", action="store_true")
    parser.add_argument("--image_max", type=int, default=20)
    parser.add_argument("--fold_size", type=int, default=10)
    parser.add_argument(
        "--enable_thinking",
        action="store_true",
        help="Enable model-side thinking for Qwen DashScope-compatible endpoints.",
    )
    parser.add_argument("--base_url", type=str, default=None)
    parser.add_argument("--api_key", type=str, default=None)
    parser.add_argument(
        "--tool_definitions_dir",
        type=str,
        default="tool_definitions",
        help="Directory containing CLI tool definition JSON files.",
    )
    parser.add_argument(
        "--cli_timeout",
        type=int,
        default=120,
        help="Timeout in seconds for each execute_cli command.",
    )
    parser.add_argument(
        "--cli_path_hint_mode",
        choices=["none", "discover", "vscode_paths"],
        default="none",
        help=(
            "Qwen CLI path hint ablation. 'discover' asks the agent to locate paths; "
            "'vscode_paths' also provides common VS Code settings/keybindings paths."
        ),
    )
    parser.add_argument(
        "--cli_inject_file_paths",
        action="store_true",
        help=(
            "For Qwen CLI mode, append one sentence listing task input file path(s) "
            "from the original OSWorld setup config."
        ),
    )
    parser.add_argument(
        "--test_config_base_dir", type=str, default="evaluation_examples"
    )

    # lm config
    parser.add_argument("--model", type=str, default="gpt-4o")
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--top_p", type=float, default=0.9)
    parser.add_argument("--max_tokens", type=int, default=1500)
    parser.add_argument("--stop_token", type=str, default=None)
    
    # example config
    parser.add_argument(
        "--app",
        type=str,
        default=None,
        help="App/domain to evaluate, e.g. vscode, vs_code, gimp. Overrides --domain when set.",
    )
    parser.add_argument("--domain", type=str, default="all")
    parser.add_argument(
        "--test_all_meta_path", type=str, default="evaluation_examples/test_all.json"
    )

    # logging related
    parser.add_argument("--result_dir", type=str, default="./results")
    parser.add_argument("--num_envs", type=int, default=1, help="Number of environments to run in parallel")  
    parser.add_argument("--log_level", type=str, choices=['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'], 
                       default='INFO', help="Set the logging level")
    # aws config
    parser.add_argument(
        "--region", type=str, default="us-east-1", help="AWS region for the VM"
    )
    parser.add_argument(
        "--provider_name", type=str, default="docker", choices=["aws", "virtualbox", "vmware", "docker", "azure"], help="Provider name"
    )
    parser.add_argument(
        "--client_password", type=str, default="", help="Client password"
    )
    parser.add_argument(
        "--screen_width", type=int, default=1920, help="Screen width"
    )
    parser.add_argument(
        "--screen_height", type=int, default=1080, help="Screen height"
    )
    args = parser.parse_args()
    return args

args = config()  # Get command line arguments first

logger = logging.getLogger()
log_level = getattr(logging, args.log_level.upper())
logger.setLevel(log_level)

datetime_str: str = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")

file_handler = logging.FileHandler(
    os.path.join("logs", "normal-{:}.log".format(datetime_str)), encoding="utf-8"
)
debug_handler = logging.FileHandler(
    os.path.join("logs", "debug-{:}.log".format(datetime_str)), encoding="utf-8"
)
stdout_handler = logging.StreamHandler(sys.stdout)

file_handler.setLevel(logging.INFO)
debug_handler.setLevel(logging.DEBUG)
stdout_handler.setLevel(log_level)

formatter = logging.Formatter(
    fmt="\x1b[1;33m[%(asctime)s \x1b[31m%(levelname)s \x1b[32m%(module)s/%(lineno)d-%(processName)s\x1b[1;33m] \x1b[0m%(message)s"
)
file_handler.setFormatter(formatter)
debug_handler.setFormatter(formatter)
stdout_handler.setFormatter(formatter)

stdout_handler.addFilter(logging.Filter("desktopenv"))

logger.addHandler(file_handler)
logger.addHandler(debug_handler)
logger.addHandler(stdout_handler)
#  }}} Logger Configs #

logger = logging.getLogger("desktopenv.experiment")


APP_ALIASES = {
    "vscode": "vs_code",
    "vs-code": "vs_code",
}

APP_DEFAULT_TOOL_REGISTRIES = {
    "vs_code": ["vscode-cli"],
    "chrome": ["cli-anything-browser"],
    "audacity": ["cli-anything-audacity-live"],
    "blender": ["cli-anything-blender"],
    "drawio": ["cli-anything-drawio"],
    "gimp": ["cli-anything-gimp"],
    "godot": ["godot-cli"],
    "kdenlive": ["cli-anything-kdenlive"],
    "obs": ["cli-anything-obs-studio"],
    "obs_studio": ["cli-anything-obs-studio"],
    "qgis": ["qgis-cli"],
    "vlc": ["vlc-cli"],
    "zotero": ["cli-anything-zotero"],
    "thunderbird": ["thunderbird-cli"],
    "libreoffice_calc": ["cli-anything-libreoffice_calc"],
    "libreoffice_impress": ["cli-anything-libreoffice_impress"],
    "libreoffice_writer": ["cli-anything-libreoffice"],
}

APP_CLI_GUI_SYNC_HINTS = {
    "chrome": (
        "- **Chrome CLI/GUI sync:**\n"
        "  Browser CLI commands operate on the current Chrome session through the accessibility tree. "
        "After navigation, clicks, or typing, inspect the updated page or query page/session state before finishing."
    ),
    "vs_code": (
        "- **CRITICAL - VS Code CLI/GUI sync:**\n"
        "  Native `code --reuse-window ...`, `code --goto ...`, and `code --diff ...` "
        "open or focus real VS Code GUI windows. After using shell commands that edit files, "
        "visually confirm VS Code refreshed the file. If VS Code shows a dirty buffer or file "
        "conflict, resolve it and save before finishing."
    ),
    "gimp": (
        "- **GIMP CLI live-image model:**\n"
        "  OSWorld task images are real image files already opened in GIMP. Use exactly the task file path "
        "as `--project` with the automatic GUI-session backend; preserve its directory, filename, and extension. Do not invent "
        "a `.gimp-cli.json` sidecar for a task image and never run `project open` on an image/XCF. Never force "
        "`--backend live`: it targets a different GIMP process. The supported GUI-session CLI edits are `filter add flip_h`, "
        "`filter add saturation --param factor=<number>`, `filter add brightness --param factor=<number>`, and "
        "`filter add contrast --param factor=<number>` followed by `project save`. For layer/canvas/draw/media/list, use GUI actions."
    ),
    "godot": (
        "- **Godot CLI/GUI sync:**\n"
        "  Godot CLI commands operate on the open project directory and can write scenes, scripts, resources, "
        "and project settings. Prefer listed `cli-anything-godot --sync-gui ...` commands for persistent project "
        "changes, then inspect the editor or project files before finishing."
    ),
    "kdenlive": (
        "- **Kdenlive CLI project model:**\n"
        "  Kdenlive CLI commands operate on the project file and media paths. After CLI edits or rendering, "
        "verify the timeline/project state or output artifact before finishing."
    ),
    "obs": (
        "- **OBS Studio CLI project model:**\n"
        "  OBS Studio CLI commands operate on the OBS project/profile representation and output files. "
        "After CLI edits, inspect the GUI scene/source state or saved project before finishing."
    ),
    "obs_studio": (
        "- **OBS Studio CLI project model:**\n"
        "  OBS Studio CLI commands operate on the OBS project/profile representation and output files. "
        "After CLI edits, inspect the GUI scene/source state or saved project before finishing."
    ),
    "qgis": (
        "- **QGIS CLI/GUI sync:**\n"
        "  QGIS CLI commands operate on the project file and can sync changes into the GUI for layers, features, "
        "symbology, layouts, processing, and exports. Use `--sync-gui` forms when available, then inspect the map "
        "canvas/layout or exported artifact before finishing."
    ),
    "audacity": (
        "- **Audacity live CLI/GUI sync:**\n"
        "  The Audacity CLI controls the open Audacity GUI session through the live scripting bridge. "
        "After selection/effect/export commands, inspect the GUI state or use get-info/export output to "
        "verify the result. Do not repeat a failed live command unchanged; inspect tracks, clips, labels, "
        "or selection state first."
    ),
    "blender": (
        "- **Blender CLI project model:**\n"
        "  Blender CLI commands operate on the specified .blend project file. After CLI edits, save the "
        "project and visually inspect or reopen/refresh the scene when GUI confirmation is needed."
    ),
    "drawio": (
        "- **Draw.io CLI project model:**\n"
        "  Draw.io CLI commands operate on the specified .drawio project file. After CLI edits, save the "
        "project and visually inspect or reopen the diagram when GUI confirmation is needed."
    ),
    "vlc": (
        "- **VLC CLI/GUI sync:**\n"
        "  vlc commands can open media in the GUI; cvlc conversion or snapshot commands write files "
        "on disk and do not update an already-open player. Inspect the output artifact or open it in VLC "
        "before relying on GUI state."
    ),
    "thunderbird": (
        "- **Thunderbird CLI/GUI behavior:**\n"
        "  Native Thunderbird CLI commands open or focus GUI windows directly. After each CLI command, "
        "wait for the relevant Thunderbird, Write, Address Book, or Calendar window and visually confirm "
        "the requested fields."
    ),
    "zotero": (
        "- **Zotero CLI/GUI sync:**\n"
        "  Zotero CLI commands inspect and modify the local Zotero library through the local API. Launch or enable "
        "the local API if needed, then verify visible collections/items, exported files, or command output."
    ),
    "libreoffice_writer": (
        "- **LibreOffice Writer CLI guidance:**\n"
        "  Use CLI only through the listed LibreOffice command forms for the current open document. "
        "Do not add reload, reopen, or revert recovery steps unless the task explicitly requires it."
    ),
    "libreoffice_calc": (
        "- **LibreOffice Calc CLI guidance:**\n"
        "  The seed spreadsheet is already open in the GUI. Use exactly the task file path provided in the instruction "
        "as the CLI `--project` path: preserve its directory, filename, and extension. Both `.xlsx` and `.ods` "
        "task files are supported as live UNO projects; do not change an `.xlsx` path to `.ods` and do not create "
        "or use a `.lo-cli.json` sidecar unless the task explicitly requests one. "
        "Do not use File > Open or a file picker for the seed; if the window is hidden, refocus the existing Calc window. "
        "Good CLI helpers are `calc list-sheets`, `calc get-cell`, `calc set-cell`, append-only `calc add-sheet`, "
        "`calc rename-sheet`, `document save`, and `export render`. "
        "Do not pass `--position` to `calc add-sheet`; use GUI if exact tab placement matters. "
        "Minimal valid examples (replace only the path with the exact task path): "
        "`cli-anything-libreoffice --json --project /home/user/Book.xlsx calc list-sheets`; "
        "`cli-anything-libreoffice --json --project /home/user/Book.xlsx calc set-cell A1 'Total' --sheet 0 --type string`; "
        "`cli-anything-libreoffice --json --project /home/user/Book.xlsx document save`. "
        "For formulas use `calc set-cell A1 '' --sheet 0 --formula=<expression>`; do not use any "
        "`libreoffice_calc_*` shell command, and no Calc scroll command exists. "
        "An `.ods` example never authorizes rewriting an `.xlsx` task path. "
        "Do not use CLI to delete sheets, undo/history, reopen, reload, revert, or look for sidecar files."
    ),
    "libreoffice_impress": (
        "- **LibreOffice Impress CLI guidance:**\n"
        "  The presentation is already open in the GUI. Use exactly the task file path provided in the instruction "
        "as the CLI `--project` path: preserve its directory, filename, and extension. Both `.pptx` and `.odp` "
        "task files are supported as live UNO projects; do not change a `.pptx` path to `.odp` and do not create "
        "or use a `.lo-cli.json` sidecar unless the task explicitly requests one. Use `impress get-slide <index>` "
        "and `impress set-slide-background <index> --color <color>` as full `cli-anything-libreoffice` commands, "
        "not invented shell commands. PNG export is supported for an open Impress project via "
        "`export render <output.png> --preset png --overwrite`. Minimal valid examples (replace only the path with "
        "the exact task path): `cli-anything-libreoffice --json --project /home/user/Deck.pptx impress list-slides`; "
        "`cli-anything-libreoffice --json --project /home/user/Deck.pptx impress get-slide 0`; "
        "`cli-anything-libreoffice --json --project /home/user/Deck.pptx document save`. "
        "Do not execute a `libreoffice_impress_*` registry label as a shell command. "
        "An `.odp` example never authorizes rewriting a `.pptx` task path. Refocus the existing window if needed."
    ),
}

_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))


def _default_cli_tarball_cache_dir() -> str:
    candidates = [
        os.environ.get("OSWORLD_CLI_TARBALL_CACHE_DIR", ""),
        os.path.join(_PROJECT_ROOT, "cache"),
    ]
    for candidate in candidates:
        if candidate and os.path.isdir(candidate):
            return candidate
    return os.path.join(_PROJECT_ROOT, "cache")


CLI_TARBALL_CACHE_DIR = _default_cli_tarball_cache_dir()


APP_CLI_INSTALL_SPECS = {
    "vlc": {
        "check": (
            "test -x /home/user/.local/bin/vlc_app_open && "
            "test -f /home/user/.local/share/osworld-vlc-app-open-v2"
        ),
        "install": (
            "mkdir -p /home/user/.local/bin && "
            "printf '#!/usr/bin/env bash\n"
            "set -u\n"
            "nohup env VLC_VERBOSE=-1 vlc --no-video-title-show \"$@\" >/tmp/vlc_app_open.log 2>&1 &\n"
            "launcher_pid=$!\n"
            "for _ in $(seq 1 20); do\n"
            "  if kill -0 \"$launcher_pid\" 2>/dev/null || pgrep -x vlc >/dev/null 2>&1; then\n"
            "    sleep 2\n"
            "    printf \"VLC launch confirmed\\n\"\n"
            "    exit 0\n"
            "  fi\n"
            "  sleep 0.25\n"
            "done\n"
            "printf \"VLC launch process did not remain available; inspect /tmp/vlc_app_open.log\\n\" >&2\n"
            "exit 1\n' "
            "> /home/user/.local/bin/vlc_app_open && "
            "chmod +x /home/user/.local/bin/vlc_app_open && "
            "mkdir -p /home/user/.local/share && touch /home/user/.local/share/osworld-vlc-app-open-v2 && "
            "echo {CLIENT_PASSWORD} | sudo -S ln -sf /home/user/.local/bin/vlc_app_open /usr/local/bin/vlc_app_open 2>/dev/null || true"
        ),
        "verify": (
            "test -x /home/user/.local/bin/vlc_app_open && "
            "test -f /home/user/.local/share/osworld-vlc-app-open-v2"
        ),
    },
    "godot": {
        "tarball": "cli-anything-godot.tar.gz",
        "vm_tarball": "/tmp/cli-anything-godot.tar.gz",
        "vm_dir": "/home/user/CLI-Anything/godot/agent-harness",
        "check": "command -v cli-anything-godot >/dev/null 2>&1 && cli-anything-godot --help >/dev/null 2>&1",
        "install": (
            "rm -rf /home/user/CLI-Anything/godot/agent-harness && "
            "mkdir -p /home/user/CLI-Anything/godot/agent-harness && "
            "tar xzf /tmp/cli-anything-godot.tar.gz -C /home/user/CLI-Anything/godot/agent-harness && "
            "python3 -m pip install --user --force-reinstall --no-cache-dir /home/user/CLI-Anything/godot/agent-harness >/tmp/godot_cli_install.log 2>&1 && "
            "echo {CLIENT_PASSWORD} | sudo -S ln -sf /home/user/.local/bin/cli-anything-godot /usr/local/bin/cli-anything-godot 2>/dev/null || true"
        ),
        "verify": "command -v cli-anything-godot >/dev/null 2>&1 && cli-anything-godot --help >/dev/null 2>&1",
    },
    "qgis": {
        "tarball": "cli-anything-qgis.tar.gz",
        "vm_tarball": "/tmp/cli-anything-qgis.tar.gz",
        "vm_dir": "/home/user/CLI-Anything/qgis/agent-harness",
        "check": "command -v cli-anything-qgis >/dev/null 2>&1 && cli-anything-qgis --help >/dev/null 2>&1",
        "install": (
            "rm -rf /home/user/CLI-Anything/qgis/agent-harness && "
            "mkdir -p /home/user/CLI-Anything/qgis/agent-harness && "
            "tar xzf /tmp/cli-anything-qgis.tar.gz -C /home/user/CLI-Anything/qgis/agent-harness && "
            "python3 -m pip install --user --force-reinstall --no-cache-dir /home/user/CLI-Anything/qgis/agent-harness >/tmp/qgis_cli_install.log 2>&1 && "
            "echo {CLIENT_PASSWORD} | sudo -S ln -sf /home/user/.local/bin/cli-anything-qgis /usr/local/bin/cli-anything-qgis 2>/dev/null || true"
        ),
        "verify": "command -v cli-anything-qgis >/dev/null 2>&1 && cli-anything-qgis --help >/dev/null 2>&1",
    },
    "obs": {
        "tarball": "cli-anything-obs-studio.tar.gz",
        "vm_tarball": "/tmp/cli-anything-obs-studio.tar.gz",
        "vm_dir": "/home/user/CLI-Anything/obs-studio/agent-harness",
        "check": "command -v cli-anything-obs-studio >/dev/null 2>&1 && cli-anything-obs-studio --help >/dev/null 2>&1",
        "install": (
            "rm -rf /home/user/CLI-Anything/obs-studio/agent-harness && "
            "mkdir -p /home/user/CLI-Anything/obs-studio/agent-harness && "
            "tar xzf /tmp/cli-anything-obs-studio.tar.gz -C /home/user/CLI-Anything/obs-studio/agent-harness && "
            "python3 -m pip install --user --force-reinstall --no-cache-dir /home/user/CLI-Anything/obs-studio/agent-harness >/tmp/obs_studio_cli_install.log 2>&1 && "
            "echo {CLIENT_PASSWORD} | sudo -S ln -sf /home/user/.local/bin/cli-anything-obs-studio /usr/local/bin/cli-anything-obs-studio 2>/dev/null || true"
        ),
        "verify": "command -v cli-anything-obs-studio >/dev/null 2>&1 && cli-anything-obs-studio --help >/dev/null 2>&1",
    },
    "obs_studio": "obs",
    "zotero": {
        "tarball": "cli-anything-zotero.tar.gz",
        "vm_tarball": "/tmp/cli-anything-zotero.tar.gz",
        "vm_dir": "/home/user/CLI-Anything/zotero/agent-harness",
        "check": "command -v cli-anything-zotero >/dev/null 2>&1 && cli-anything-zotero --help >/dev/null 2>&1",
        "install": (
            "rm -rf /home/user/CLI-Anything/zotero/agent-harness && "
            "mkdir -p /home/user/CLI-Anything/zotero/agent-harness && "
            "tar xzf /tmp/cli-anything-zotero.tar.gz -C /home/user/CLI-Anything/zotero/agent-harness && "
            "python3 -m pip install --user --force-reinstall --no-cache-dir /home/user/CLI-Anything/zotero/agent-harness >/tmp/zotero_cli_install.log 2>&1 && "
            "echo {CLIENT_PASSWORD} | sudo -S ln -sf /home/user/.local/bin/cli-anything-zotero /usr/local/bin/cli-anything-zotero 2>/dev/null || true"
        ),
        "verify": "command -v cli-anything-zotero >/dev/null 2>&1 && cli-anything-zotero --help >/dev/null 2>&1",
    },
    "blender": {
        "tarball": None,
        "vm_tarball": "",
        "vm_dir": "/home/user/CLI-Anything/blender/agent-harness",
        "check": (
            "command -v cli-anything-blender >/dev/null 2>&1 || "
            "test -x /home/user/.local/bin/cli-anything-blender"
        ),
        "install": (
            "if test -d /home/user/CLI-Anything/blender/agent-harness; then "
            "python3 -m pip install --user --force-reinstall --no-cache-dir /home/user/CLI-Anything/blender/agent-harness >/tmp/blender_cli_install.log 2>&1; "
            "chmod +x /home/user/.local/bin/cli-anything-blender 2>/dev/null || true; "
            "echo {CLIENT_PASSWORD} | sudo -S ln -sf /home/user/.local/bin/cli-anything-blender /usr/local/bin/cli-anything-blender 2>/dev/null || true; "
            "else echo BLENDER_CLI_HARNESS_MISSING; false; fi"
        ),
        "verify": (
            "(command -v cli-anything-blender >/dev/null 2>&1 || "
            "test -x /home/user/.local/bin/cli-anything-blender) && "
            "cli-anything-blender --help >/dev/null 2>&1"
        ),
    },
    "drawio": {
        "tarball": None,
        "vm_tarball": "",
        "vm_dir": "/home/user/CLI-Anything/drawio/agent-harness",
        "check": (
            "command -v cli-anything-drawio >/dev/null 2>&1 || "
            "test -x /home/user/.local/bin/cli-anything-drawio"
        ),
        "install": (
            "if test -d /home/user/CLI-Anything/drawio/agent-harness; then "
            "python3 -m pip install --user --force-reinstall --no-cache-dir /home/user/CLI-Anything/drawio/agent-harness >/tmp/drawio_cli_install.log 2>&1; "
            "chmod +x /home/user/.local/bin/cli-anything-drawio 2>/dev/null || true; "
            "echo {CLIENT_PASSWORD} | sudo -S ln -sf /home/user/.local/bin/cli-anything-drawio /usr/local/bin/cli-anything-drawio 2>/dev/null || true; "
            "else echo DRAWIO_CLI_HARNESS_MISSING; false; fi"
        ),
        "verify": (
            "(command -v cli-anything-drawio >/dev/null 2>&1 || "
            "test -x /home/user/.local/bin/cli-anything-drawio) && "
            "cli-anything-drawio --help >/dev/null 2>&1"
        ),
    },
    "audacity": {
        "tarball": "cli-anything-audacity-live.tar.gz",
        "vm_tarball": "/tmp/cli-anything-audacity-live.tar.gz",
        "vm_dir": "/home/user/CLI-Anything/audacity-live/agent-harness",
        "check": (
            "test -x /home/user/.local/bin/cli-anything-audacity-live && "
            "/home/user/.local/bin/cli-anything-audacity-live --help >/dev/null 2>&1"
        ),
        "install": (
            "rm -rf /home/user/CLI-Anything/audacity-live/agent-harness && "
            "mkdir -p /home/user/CLI-Anything/audacity-live/agent-harness && "
            "tar xzf /tmp/cli-anything-audacity-live.tar.gz -C /home/user/CLI-Anything/audacity-live/agent-harness && "
            "python3 -m pip install --user --force-reinstall --no-cache-dir /home/user/CLI-Anything/audacity-live/agent-harness >/tmp/audacity_live_cli_install.log 2>&1 && "
            "chmod +x /home/user/.local/bin/cli-anything-audacity-live 2>/dev/null || true; "
            "echo {CLIENT_PASSWORD} | sudo -S ln -sf /home/user/.local/bin/cli-anything-audacity-live /usr/local/bin/cli-anything-audacity-live 2>/dev/null || true; "
            "for pair in "
            "audacity_import:import "
            "audacity_get_info:get-info "
            "audacity_select_all:select-all "
            "audacity_select_time:select-time "
            "audacity_select_tracks:select-tracks "
            "audacity_normalize:normalize "
            "audacity_fade_in:fade-in "
            "audacity_fade_out:fade-out "
            "audacity_amplify:amplify "
            "audacity_change_pitch:change-pitch "
            "audacity_change_speed:change-speed "
            "audacity_label_add:label-add "
            "audacity_export:export "
            "audacity_run:run "
            "audacity_reverse:reverse "
            "audacity_track_new:track-new; do "
            "name=${pair%%:*}; sub=${pair#*:}; "
            "printf '#!/usr/bin/env bash\\nexec /home/user/.local/bin/cli-anything-audacity-live %s \"$@\"\\n' \"$sub\" > /home/user/.local/bin/$name; "
            "chmod +x /home/user/.local/bin/$name; "
            "echo {CLIENT_PASSWORD} | sudo -S ln -sf /home/user/.local/bin/$name /usr/local/bin/$name 2>/dev/null || true; "
            "done"
        ),
        "verify": (
            "test -x /home/user/.local/bin/cli-anything-audacity-live && "
            "/home/user/.local/bin/cli-anything-audacity-live --help >/dev/null 2>&1 && "
            "test -x /home/user/.local/bin/audacity_select_all && "
            "test -x /home/user/.local/bin/audacity_export"
        ),
    },
    "gimp": {
        "tarball": "cli-anything-gimp-gui-v6-20260722.tar.gz",
        "vm_tarball": "/tmp/cli-anything-gimp.tar.gz",
        "vm_dir": "/home/user/CLI-Anything/gimp/agent-harness",
        "check": "test -x /home/user/.local/bin/cli-anything-gimp && /home/user/.local/bin/cli-anything-gimp --help 2>&1 | grep -q -- '--backend' && test -f /home/user/.local/share/cli-anything-gimp-gui-v6",
        "install": (
            "rm -rf /home/user/CLI-Anything/gimp/agent-harness && "
            "mkdir -p /home/user/CLI-Anything/gimp/agent-harness && "
            "tar xzf /tmp/cli-anything-gimp.tar.gz -C /home/user/CLI-Anything/gimp/agent-harness && "
            "python3 -m pip install --user --force-reinstall --no-cache-dir --no-deps /home/user/CLI-Anything/gimp/agent-harness >/tmp/gimp_cli_pip_install.log 2>&1 && "
            "mkdir -p /home/user/.local/share && touch /home/user/.local/share/cli-anything-gimp-gui-v6"
        ),
        "verify": "test -x /home/user/.local/bin/cli-anything-gimp && /home/user/.local/bin/cli-anything-gimp --help 2>&1 | grep -q -- '--backend' && test -f /home/user/.local/share/cli-anything-gimp-gui-v6",
    },
    "libreoffice_writer": {
        "tarball": "cli-anything-libreoffice-unolive-v18-impress-background-nullfix-20260722.tar.gz",
        "vm_tarball": "/tmp/cli-anything-libreoffice.tar.gz",
        "vm_dir": "/home/user/CLI-Anything/libreoffice/agent-harness",
        "check": (
            "test -x /home/user/.local/bin/cli-anything-libreoffice && "
            "/home/user/.local/bin/cli-anything-libreoffice --help >/dev/null 2>&1 && "
            "test -f /home/user/.local/share/cli-anything-libreoffice-unolive-v18"
        ),
        "install": (
            "rm -rf /home/user/CLI-Anything/libreoffice/agent-harness && "
            "mkdir -p /home/user/CLI-Anything/libreoffice/agent-harness /home/user/.local/bin && "
            "tar xzf /tmp/cli-anything-libreoffice.tar.gz -C /home/user/CLI-Anything/libreoffice/agent-harness && "
            "printf '%s\\n' '#!/bin/sh' 'PYTHONPATH=/home/user/CLI-Anything/libreoffice/agent-harness:${PYTHONPATH} exec python3 -m cli_anything.libreoffice.libreoffice_cli \"$@\"' > /home/user/.local/bin/cli-anything-libreoffice && "
            "chmod +x /home/user/.local/bin/cli-anything-libreoffice; "
            "echo {CLIENT_PASSWORD} | sudo -S ln -sf /home/user/.local/bin/cli-anything-libreoffice /usr/local/bin/cli-anything-libreoffice 2>/dev/null || true; "
            "mkdir -p /home/user/.local/share && touch /home/user/.local/share/cli-anything-libreoffice-unolive-v18"
        ),
        "verify": (
            "test -x /home/user/.local/bin/cli-anything-libreoffice && "
            "/home/user/.local/bin/cli-anything-libreoffice --help >/dev/null 2>&1 && "
            "test -f /home/user/.local/share/cli-anything-libreoffice-unolive-v18"
        ),
    },
    "libreoffice_calc": "libreoffice_writer",
    "libreoffice_impress": "libreoffice_writer",
    "kdenlive": {
        "tarball": "cli-anything-kdenlive.tar.gz",
        "vm_tarball": "/tmp/cli-anything-kdenlive.tar.gz",
        "vm_dir": "/home/user/CLI-Anything/kdenlive/agent-harness",
        "check": "command -v cli-anything-kdenlive >/dev/null 2>&1 && cli-anything-kdenlive --help >/dev/null 2>&1",
        "install": (
            "rm -rf /home/user/CLI-Anything/kdenlive/agent-harness && "
            "mkdir -p /home/user/CLI-Anything/kdenlive/agent-harness && "
            "tar xzf /tmp/cli-anything-kdenlive.tar.gz -C /home/user/CLI-Anything/kdenlive/agent-harness && "
            "python3 -m pip install --user --force-reinstall --no-cache-dir /home/user/CLI-Anything/kdenlive/agent-harness >/tmp/kdenlive_cli_install.log 2>&1 && "
            "echo {CLIENT_PASSWORD} | sudo -S ln -sf /home/user/.local/bin/cli-anything-kdenlive /usr/local/bin/cli-anything-kdenlive 2>/dev/null || true"
        ),
        "verify": "command -v cli-anything-kdenlive >/dev/null 2>&1 && cli-anything-kdenlive --help >/dev/null 2>&1",
    },
}


def normalize_app_name(app_or_domain: str) -> str:
    normalized = (app_or_domain or "").strip()
    return APP_ALIASES.get(normalized, normalized)


def selected_domain(run_args: argparse.Namespace) -> str:
    return normalize_app_name(run_args.app) if run_args.app else normalize_app_name(run_args.domain)


def result_model_name(run_args: argparse.Namespace) -> str:
    if run_args.agent == "qwen":
        return f"qwen-{run_args.mode}-{run_args.model}"
    return run_args.model


def distribute_tasks(test_all_meta: dict) -> List[tuple]:
    all_tasks = []
    for domain, examples in test_all_meta.items():
        for example_id in examples:
            all_tasks.append((domain, example_id))
    return all_tasks


def write_agent_token_usage(agent, example_result_dir: str, task_id: str, domain: str) -> None:
    usage = getattr(agent, "token_usage", None) or {}
    payload = {
        "task_id": task_id,
        "domain": domain,
        "agent": agent.__class__.__name__,
        "calls": int(usage.get("calls", 0) or 0),
        "input_tokens": int(usage.get("input_tokens", 0) or 0),
        "output_tokens": int(usage.get("output_tokens", 0) or 0),
        "total_tokens": int(usage.get("total_tokens", 0) or 0),
        "cached_input_tokens": int(usage.get("cached_input_tokens", 0) or 0),
        "reasoning_output_tokens": int(usage.get("reasoning_output_tokens", 0) or 0),
        "per_call": usage.get("per_call", []),
    }
    with open(os.path.join(example_result_dir, "token_usage.json"), "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")


def build_agent(run_args: argparse.Namespace):
    if run_args.agent == "prompt":
        if run_args.mode == "CLI":
            logger.warning("--mode CLI is only supported by --agent qwen; PromptAgent will run without execute_cli.")
        return PromptAgent(
            model=run_args.model,
            max_tokens=run_args.max_tokens,
            top_p=run_args.top_p,
            temperature=run_args.temperature,
            action_space=run_args.action_space,
            observation_type=run_args.observation_type,
            max_trajectory_length=run_args.max_trajectory_length,
            client_password=run_args.client_password,
        )

    if run_args.observation_type != "screenshot":
        raise ValueError("QwenAgent supports only --observation_type screenshot")
    return QwenAgent(
        model=run_args.model,
        max_tokens=run_args.max_tokens,
        top_p=run_args.top_p,
        temperature=run_args.temperature,
        action_space=run_args.action_space,
        observation_type=run_args.observation_type,
        coordinate_type=run_args.coord,
        add_thought_prefix=run_args.add_thought_prefix,
        history_n=run_args.history_n,
        image_max=run_args.image_max,
        fold_size=run_args.fold_size,
        enable_thinking=run_args.enable_thinking,
        base_url=run_args.base_url,
        api_key=run_args.api_key,
        use_cli=run_args.mode == "CLI",
        cli_gui_sync_hint="",
        cli_path_hint_mode=run_args.cli_path_hint_mode,
    )


def default_tools_for_domain(domain: str) -> List[str]:
    return APP_DEFAULT_TOOL_REGISTRIES.get(normalize_app_name(domain), [])


def cli_gui_sync_hint_for_domain(domain: str) -> str:
    return APP_CLI_GUI_SYNC_HINTS.get(normalize_app_name(domain), "")


def _resolved_cli_install_spec(domain: str):
    spec = APP_CLI_INSTALL_SPECS.get(normalize_app_name(domain))
    if isinstance(spec, str):
        spec = APP_CLI_INSTALL_SPECS.get(spec)
    return spec if isinstance(spec, dict) else None


def cli_install_setup_for_domain(domain: str) -> List[dict]:
    spec = _resolved_cli_install_spec(domain)
    if not spec:
        return []

    check = spec["check"]
    install = spec["install"]
    verify = spec["verify"]
    command = (
        f"set -e; "
        f"if {check}; then echo CLI_ALREADY_INSTALLED; "
        f"else {install}; fi; "
        f"{verify}; "
        f"echo CLI_READY"
    )
    setup_steps = []
    tarball_name = spec.get("tarball")
    if tarball_name:
        tarball = os.path.join(CLI_TARBALL_CACHE_DIR, tarball_name)
        if not os.path.exists(tarball):
            logger.warning("CLI install tarball not found for %s: %s", domain, tarball)
            return []
        setup_steps.append(
            {
            "type": "upload_file",
            "parameters": {
                "files": [
                    {
                        "local_path": tarball,
                        "path": spec["vm_tarball"],
                    }
                ]
            },
            }
        )
    setup_steps.append(
        {
            "type": "execute",
            "parameters": {
                "command": ["bash", "-lc", command],
                "shell": False,
            },
        }
    )
    return setup_steps


def prepare_example_for_cli_mode(example: dict, run_args: argparse.Namespace, domain: str) -> dict:
    prepared = copy.deepcopy(example)
    if run_args.agent != "qwen" or run_args.mode != "CLI":
        return prepared

    if run_args.cli_inject_file_paths:
        inject_task_file_paths(prepared, domain)

    setup_steps = cli_install_setup_for_domain(domain)
    if not setup_steps:
        return prepared

    existing_config = prepared.get("config") or []
    if not isinstance(existing_config, list):
        logger.warning(
            "Task %s/%s has non-list config; skipping CLI install setup injection.",
            domain,
            prepared.get("id", "<unknown>"),
        )
        return prepared

    prepared["config"] = setup_steps + existing_config
    logger.info(
        "Injected %d CLI install setup steps for %s/%s",
        len(setup_steps),
        domain,
        prepared.get("id", "<unknown>"),
    )
    return prepared


def _normalize_vm_user_path(path: str) -> str:
    path = str(path or "").strip()
    if not path:
        return ""
    if path.startswith("/"):
        return path
    if path.startswith("~/"):
        return "/home/user/" + path[2:]
    return "/home/user/" + path.lstrip("./")


def _extract_task_file_paths(example: dict) -> List[str]:
    paths: List[str] = []

    def add_path(value: object) -> None:
        path = _normalize_vm_user_path(str(value or ""))
        if path and path not in paths:
            paths.append(path)

    for step in example.get("config") or []:
        if not isinstance(step, dict):
            continue
        step_type = step.get("type")
        params = step.get("parameters") or {}
        if not isinstance(params, dict):
            continue
        if step_type in {"download", "upload_file"}:
            for item in params.get("files") or []:
                if isinstance(item, dict) and item.get("path"):
                    add_path(item.get("path"))
        elif step_type == "open" and params.get("path"):
            add_path(params.get("path"))
        elif step_type == "launch":
            command = params.get("command") or []
            if isinstance(command, list):
                for part in command:
                    text = str(part)
                    if text.startswith(("/home/user/", "~/")):
                        add_path(text)
    return paths


def inject_task_file_paths(example: dict, domain: str) -> None:
    paths = _extract_task_file_paths(example)
    if not paths:
        return
    sentence = "Task file path(s): " + ", ".join(paths) + "."
    instruction = str(example.get("instruction", "")).rstrip()
    if sentence in instruction:
        return
    example["instruction"] = f"{instruction}\n\n{sentence}" if instruction else sentence
    logger.info(
        "Injected task file path hint for %s/%s: %s",
        domain,
        example.get("id", "<unknown>"),
        ", ".join(paths),
    )


def configure_agent_for_example(agent, run_args: argparse.Namespace, domain: str, example: dict) -> None:
    if run_args.agent != "qwen":
        return
    if run_args.mode != "CLI":
        agent.use_cli = False
        agent.cli_tools = []
        agent.cli_gui_sync_hint = ""
        return

    agent.use_cli = True
    agent.cli_gui_sync_hint = cli_gui_sync_hint_for_domain(domain)
    tools_field = example.get("tools") or default_tools_for_domain(domain)
    try:
        agent.cli_tools = load_tools(tools_field, run_args.tool_definitions_dir) if tools_field else []
        if domain == "gimp":
            # The OSWorld GIMP VM exposes a GUI-session backend, not the full
            # sidecar registry. Advertising unsupported project/layer/media
            # commands trains the model into deterministic CLI failures.
            supported = {"gimp_filter_add", "gimp_project_save", "gimp_project_info"}
            agent.cli_tools = [tool for tool in agent.cli_tools if tool.get("name") in supported]
    except Exception as exc:
        logger.warning(
            "Failed to load CLI tools for %s/%s from %s: %s. Falling back to generic execute_cli.",
            domain,
            example.get("id", "<unknown>"),
            run_args.tool_definitions_dir,
            exc,
        )
        agent.cli_tools = []


def process_signal_handler(signum, frame, env_idx):
    """Signal handler for child processes to gracefully shut down their environments."""
    logger.info(f"Process {env_idx + 1} received signal {signum}. Shutting down...")
    
    # Get the active_environments from the caller's frame
    local_vars = frame.f_locals
    active_environments = local_vars.get('active_environments', [])
    
    # Close environment in the current process context
    for env in active_environments:
        if env is not None:
            try:
                logger.info(f"Process {env_idx + 1} closing environment...")
                env.close()
                logger.info(f"Process {env_idx + 1} environment closed successfully")
            except Exception as e:
                logger.error(f"Process {env_idx + 1} error closing environment: {e}")
    
    logger.info(f"Process {env_idx + 1} shutdown complete. Exiting.")
    sys.exit(0)


def run_env_tasks(task_queue: Queue, args: argparse.Namespace, shared_scores: list):
    active_environments = []
    env = None
    try:
        screen_size = (args.screen_width, args.screen_height)
        env_kwargs = dict(
            path_to_vm=args.path_to_vm,
            action_space=args.action_space,
            provider_name=args.provider_name,
            screen_size=screen_size,
            headless=args.headless,
            os_type="Ubuntu",
            require_a11y_tree=args.observation_type in ["a11y_tree", "screenshot_a11y_tree", "som"],
            enable_proxy=True,
            client_password=args.client_password,
        )
        if "vm_secret_mounts" in inspect.signature(DesktopEnv.__init__).parameters:
            env_kwargs["vm_secret_mounts"] = args.vm_secret_mount
        if args.provider_name == "aws":
            from desktop_env.providers.aws.manager import IMAGE_ID_MAP
            REGION = args.region
            ami_id = IMAGE_ID_MAP[REGION].get(screen_size, IMAGE_ID_MAP[REGION][(1920, 1080)])
            env_kwargs["region"] = REGION
            env_kwargs["snapshot_name"] = ami_id
        env = DesktopEnv(**env_kwargs)
        active_environments.append(env)
        agent = build_agent(args)

        logger.info(
            "Process %s started with agent=%s mode=%s.",
            current_process().name,
            args.agent,
            args.mode,
        )
        while True:
            try:
                item = task_queue.get(timeout=5)
            except Exception:
                break
            domain, example_id = item
            try:
                config_file = os.path.join(
                    args.test_config_base_dir, f"examples/{domain}/{example_id}.json"
                )
                with open(config_file, "r", encoding="utf-8") as f:
                    example = json.load(f)
                example = prepare_example_for_cli_mode(example, args, domain)
                configure_agent_for_example(agent, args, domain, example)
                logger.info(f"[{current_process().name}][Domain]: {domain}")
                logger.info(f"[{current_process().name}][Example ID]: {example_id}")
                if args.agent == "qwen":
                    logger.info(
                        "[%s][Mode]: %s cli_tools=%d",
                        current_process().name,
                        args.mode,
                        len(getattr(agent, "cli_tools", []) or []),
                    )
                logger.info(f"[{current_process().name}][Instruction]: {example['instruction']}")
                example_result_dir = os.path.join(
                    args.result_dir,
                    args.action_space,
                    args.observation_type,
                    result_model_name(args),
                    domain,
                    example_id,
                )
                os.makedirs(example_result_dir, exist_ok=True)
                try:
                    runner = lib_run_single.run_single_example
                    if (
                        args.agent == "qwen"
                        and args.mode == "CLI"
                        and hasattr(lib_run_single, "run_single_example_gui_cli")
                    ):
                        runner = lib_run_single.run_single_example_gui_cli
                    logger.info(
                        "[%s][Runner]: %s",
                        current_process().name,
                        getattr(runner, "__name__", str(runner)),
                    )
                    runner(
                        agent,
                        env,
                        example,
                        args.max_steps,
                        example["instruction"],
                        args,
                        example_result_dir,
                        shared_scores,
                    )
                    write_agent_token_usage(
                        agent,
                        example_result_dir,
                        task_id=example_id,
                        domain=domain,
                    )
                except Exception as e:
                    import traceback
                    tb = traceback.format_exc()
                    logger.error(f"Exception in {current_process().name} {domain}/{example_id}: {e}")
                    logger.error(tb)
                    try:
                        with open(os.path.join(example_result_dir, "failure.json"), "w", encoding="utf-8") as f:
                            json.dump(
                                {
                                    "domain": domain,
                                    "task_id": example_id,
                                    "exception_type": type(e).__name__,
                                    "error": str(e),
                                    "traceback": tb,
                                },
                                f,
                                indent=2,
                            )
                            f.write("\n")
                    except Exception as failure_e:
                        logger.error(f"Failed to write failure.json: {failure_e}")
                    try:
                        write_agent_token_usage(
                            agent,
                            example_result_dir,
                            task_id=example_id,
                            domain=domain,
                        )
                    except Exception as usage_e:
                        logger.error(f"Failed to write token usage after exception: {usage_e}")
                    try:
                        env.controller.end_recording(
                            os.path.join(example_result_dir, "recording.mp4")
                        )
                    except Exception as rec_e:
                        logger.error(f"Failed to end recording: {rec_e}")
                    with open(os.path.join(example_result_dir, "traj.jsonl"), "a") as f:
                        f.write(
                            json.dumps(
                                {"Error": f"{domain}/{example_id} - {e}"}
                            )
                        )
                        f.write("\n")
            except Exception as e:
                logger.error(f"Task-level error in {current_process().name}: {e}")
                import traceback
                logger.error(traceback.format_exc())
    except Exception as e:
        logger.error(f"Process-level error in {current_process().name}: {e}")
        import traceback
        logger.error(traceback.format_exc())
    finally:
        logger.info(f"{current_process().name} cleaning up environment...")
        try:
            if env:
                env.close()
                logger.info(f"{current_process().name} environment closed successfully")
        except Exception as e:
            logger.error(f"{current_process().name} error during environment cleanup: {e}")


def signal_handler(signum, frame):
    """Handle termination signals (SIGINT, SIGTERM) to gracefully shutdown environments."""
    global is_terminating, active_environments, processes
    
    # Avoid duplicate handling
    if is_terminating:
        return
    
    is_terminating = True
    logger.info(f"Received signal {signum}. Gracefully shutting down...")

    if current_process().name != "MainProcess":
        for env in active_environments:
            try:
                logger.info("Closing environment in child process...")
                env.close()
                logger.info("Child process environment closed successfully")
            except Exception as e:
                logger.error(f"Error closing child process environment: {e}")
        logger.info("Child process signal cleanup complete. Exiting.")
        sys.exit(0)
    
    # Close all registered environments in the main process
    for env in active_environments:
        try:
            logger.info(f"Closing environment...")
            env.close()
            logger.info(f"Environment closed successfully")
        except Exception as e:
            logger.error(f"Error closing environment: {e}")
    
    # Send termination signal to all child processes first
    for p in processes:
        try:
            alive = p.is_alive()
        except AssertionError:
            alive = False
        if alive:
            try:
                logger.info(f"Sending termination signal to process {p.name}...")
                p.terminate()
            except Exception as e:
                logger.error(f"Error sending termination signal to process: {e}")
    
    # Allow a short time for processes to handle their own cleanup
    time.sleep(1)
    
    # Forcefully terminate any processes that didn't exit
    for p in processes:
        try:
            alive = p.is_alive()
        except AssertionError:
            alive = False
        if alive:
            try:
                logger.info(f"Forcefully terminating process {p.name}...")
                import signal as sig
                os.kill(p.pid, sig.SIGKILL)
            except Exception as e:
                logger.error(f"Error forcefully terminating process: {e}")
    
    logger.info("Shutdown complete. Exiting.")
    sys.exit(0)


def test(args: argparse.Namespace, test_all_meta: dict) -> None:
    global processes
    logger.info("Args: %s", args)
    all_tasks = distribute_tasks(test_all_meta)
    logger.info(f"Total tasks: {len(all_tasks)}")
    with Manager() as manager:
        shared_scores = manager.list()
        task_queue = manager.Queue()
        for item in all_tasks:
            task_queue.put(item)
        num_envs = args.num_envs
        worker_start_delay_secs = float(os.environ.get("OSWORLD_WORKER_START_DELAY_SECS", "0"))
        processes = []
        for i in range(num_envs):
            p = Process(
                target=run_env_tasks,
                args=(task_queue, args, shared_scores),
                name=f"EnvProcess-{i+1}"
            )
            p.daemon = True
            p.start()
            processes.append(p)
            logger.info(f"Started process {p.name} with PID {p.pid}")
            if worker_start_delay_secs > 0 and i + 1 < num_envs:
                logger.info(
                    "Waiting %.1fs before starting the next worker.",
                    worker_start_delay_secs,
                )
                time.sleep(worker_start_delay_secs)
        try:
            while True:
                alive_count = 0
                for idx, p in enumerate(processes):
                    if not p.is_alive():
                        logger.warning(f"Process {p.name} died, restarting...")
                        new_p = Process(
                            target=run_env_tasks,
                            args=(task_queue, args, shared_scores),
                            name=f"EnvProcess-Restart-{idx+1}"
                        )
                        new_p.daemon = True
                        new_p.start()
                        processes[idx] = new_p
                        logger.info(f"Restarted process {new_p.name} with PID {new_p.pid}")
                    else:
                        alive_count += 1
                if task_queue.empty():
                    logger.info("All tasks finished.")
                    break
                if alive_count == 0:
                    logger.error("All processes died, exiting.")
                    break
                time.sleep(5)
            for p in processes:
                p.join()
        except KeyboardInterrupt:
            logger.info("Main process received KeyboardInterrupt. Initiating graceful shutdown...")
            raise
        except Exception as e:
            logger.error(f"Unexpected error while waiting for processes: {e}", exc_info=True)
            for p in processes:
                if p.is_alive():
                    try:
                        logger.info(f"Terminating process {p.name} due to error...")
                        p.terminate()
                    except Exception as term_e:
                        logger.error(f"Error terminating process {p.name}: {term_e}")
            raise
        scores = list(shared_scores)
    logger.info(f"Average score: {sum(scores) / len(scores) if scores else 0}")


def get_unfinished(
    action_space, use_model, observation_type, result_dir, total_file_json
):
    target_dir = os.path.join(result_dir, action_space, observation_type, use_model)

    if not os.path.exists(target_dir):
        return total_file_json

    finished = {}
    for domain in os.listdir(target_dir):
        finished[domain] = []
        domain_path = os.path.join(target_dir, domain)
        if os.path.isdir(domain_path):
            for example_id in os.listdir(domain_path):
                if example_id == "onboard":
                    continue
                example_path = os.path.join(domain_path, example_id)
                if os.path.isdir(example_path):
                    if "result.txt" not in os.listdir(example_path):
                        # Remove stale incomplete artifacts before retrying, including
                        # message/image subdirectories created by CLI trajectories.
                        shutil.rmtree(example_path)
                    else:
                        finished[domain].append(example_id)

    if not finished:
        return total_file_json

    for domain, examples in finished.items():
        if domain in total_file_json:
            total_file_json[domain] = [
                x for x in total_file_json[domain] if x not in examples
            ]

    return total_file_json


def get_result(action_space, use_model, observation_type, result_dir, total_file_json):
    target_dir = os.path.join(result_dir, action_space, observation_type, use_model)
    if not os.path.exists(target_dir):
        print("New experiment, no result yet.")
        return None

    all_result = []

    for domain in os.listdir(target_dir):
        domain_path = os.path.join(target_dir, domain)
        if os.path.isdir(domain_path):
            for example_id in os.listdir(domain_path):
                example_path = os.path.join(domain_path, example_id)
                if os.path.isdir(example_path):
                    if "result.txt" in os.listdir(example_path):
                        # empty all files under example_id
                        try:
                            all_result.append(
                                float(
                                    open(
                                        os.path.join(example_path, "result.txt"), "r"
                                    ).read()
                                )
                            )
                        except:
                            all_result.append(0.0)

    if not all_result:
        print("New experiment, no result yet.")
        return None
    else:
        print("Current Success Rate:", sum(all_result) / len(all_result) * 100, "%")
        return all_result


if __name__ == "__main__":
    ####### The complete version of the list of examples #######
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    
    # Register signal handlers for graceful termination
    signal.signal(signal.SIGINT, signal_handler)  # Handle Ctrl+C
    signal.signal(signal.SIGTERM, signal_handler)  # Handle termination signal
    
    try:
        args = globals()["args"]
        
        # save args to json in result_dir/action_space/observation_type/model/args.json
        path_to_args = os.path.join(
                args.result_dir,
                args.action_space,
                args.observation_type,
                result_model_name(args),
                "args.json",
            )
        os.makedirs(os.path.dirname(path_to_args), exist_ok=True)
        with open(path_to_args, "w", encoding="utf-8") as f:
            json.dump(vars(args), f, indent=4)

        with open(args.test_all_meta_path, "r", encoding="utf-8") as f:
            test_all_meta = json.load(f)

        domain = selected_domain(args)
        if domain != "all":
            if domain not in test_all_meta:
                raise KeyError(
                    f"Unknown app/domain '{domain}'. Available domains: {sorted(test_all_meta.keys())}"
                )
            test_all_meta = {domain: test_all_meta[domain]}

        test_file_list = get_unfinished(
            args.action_space,
            result_model_name(args),
            args.observation_type,
            args.result_dir,
            test_all_meta,
        )
        left_info = ""
        for domain in test_file_list:
            left_info += f"{domain}: {len(test_file_list[domain])}\n"
        logger.info(f"Left tasks:\n{left_info}")

        get_result(
            args.action_space,
            result_model_name(args),
            args.observation_type,
            args.result_dir,
            test_all_meta,
        )
        test(args, test_file_list)
    except KeyboardInterrupt:
        logger.info("Main process received KeyboardInterrupt.")
        # Signal handler will take care of cleanup
    except Exception as e:
        logger.error(f"Unexpected error in main process: {e}", exc_info=True)
        # Also trigger cleanup for unhandled exceptions
        signal_handler(signal.SIGTERM, None)
    finally:
        # Final cleanup in case any environments or processes remain
        logger.info("Main process final cleanup...")
        for env in active_environments:
            if env is not None:
                try:
                    logger.info(f"Closing environment in final cleanup...")
                    env.close()
                    logger.info(f"Environment closed successfully in final cleanup")
                except Exception as e:
                    logger.error(f"Error during final environment cleanup: {e}")
        
        # First try gentle termination
        for p in processes:
            if p is not None and p.is_alive():
                try:
                    logger.info(f"Terminating process {p.name}...")
                    p.terminate()
                except Exception as e:
                    logger.error(f"Error terminating process: {e}")
        
        # Wait a moment for processes to terminate
        time.sleep(1)
        
        # Then force kill if needed
        for p in processes:
            if p is not None and p.is_alive():
                try:
                    logger.info(f"Force killing process {p.name}...")
                    os.kill(p.pid, signal.SIGKILL)
                    logger.info(f"Process {p.name} force killed")
                except Exception as e:
                    logger.error(f"Error force killing process: {e}")
