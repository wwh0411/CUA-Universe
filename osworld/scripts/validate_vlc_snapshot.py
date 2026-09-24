#!/usr/bin/env python3
"""Direct smoke test for VLC scene snapshot output normalization."""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from desktop_env.desktop_env import DesktopEnv

TASK_ID = "efcf0d81-0835-4880-b2fd-d866e8bc2294"
DOMAIN = "vlc"
VIDEO = "/home/user/Desktop/Interstellar Movie - Official Trailer.mp4"
OUTPUT = "/home/user/Desktop/background.png"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vm", required=True)
    args = parser.parse_args()
    with open(f"evaluation_examples/examples/{DOMAIN}/{TASK_ID}.json", encoding="utf-8") as handle:
        example = json.load(handle)
    env = None
    try:
        env = DesktopEnv(path_to_vm=args.vm, provider_name="docker", headless=True,
                         action_space="pyautogui", require_a11y_tree=False,
                         enable_proxy=False, client_password="password")
        env.reset(task_config=example)
        command = (
            f"mkdir -p /home/user/Desktop && "
            f"cvlc --no-audio --no-video-title-show --start-time=0.5 --stop-time=1.5 "
            f"--video-filter=scene --scene-path=/home/user/Desktop --scene-prefix=background "
            f"--scene-format=png --scene-ratio=1 {VIDEO!r} vlc://quit && "
            "f=$(find /home/user/Desktop -maxdepth 1 -type f -name 'background*.png' -printf '%T@ %p\\n' | sort -n | tail -1 | cut -d' ' -f2-) && "
            f"test -n \"$f\" && mv -f \"$f\" {OUTPUT!r} && test -s {OUTPUT!r}"
        )
        result = env.controller.run_bash_script(command, timeout=180)
        print(f"SNAPSHOT_RESULT {result}", flush=True)
        return 0 if isinstance(result, dict) and result.get("returncode") == 0 else 2
    finally:
        if env is not None:
            env.close()


if __name__ == "__main__":
    raise SystemExit(main())
