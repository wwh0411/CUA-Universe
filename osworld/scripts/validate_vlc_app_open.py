#!/usr/bin/env python3
"""Verify non-blocking VLC GUI launch against an official OSWorld setup."""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from desktop_env.desktop_env import DesktopEnv

_argv = sys.argv[:]
sys.argv = [sys.argv[0]]
from scripts.python.run_multienv import prepare_example_for_cli_mode
sys.argv = _argv


TASK_ID = "59f21cfb-0120-4326-b255-a5b827b38967"
DOMAIN = "vlc"
VIDEO = "/home/user/Desktop/Rick Astley - Never Gonna Give You Up (Official Music Video).mp4"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vm", required=True)
    args = parser.parse_args()
    with open(f"evaluation_examples/examples/{DOMAIN}/{TASK_ID}.json", encoding="utf-8") as handle:
        example = prepare_example_for_cli_mode(
            json.load(handle), argparse.Namespace(agent="qwen", mode="CLI", cli_inject_file_paths=False), DOMAIN
        )
    env = None
    try:
        env = DesktopEnv(path_to_vm=args.vm, provider_name="docker", headless=True,
                         action_space="pyautogui", require_a11y_tree=False,
                         enable_proxy=False, client_password="password")
        env.reset(task_config=example)
        result = env.controller.run_bash_script(f"vlc_app_open {VIDEO!r}", timeout=30)
        print(f"VLC_OPEN_RESULT {result}", flush=True)
        return 0 if isinstance(result, dict) and result.get("returncode") == 0 else 2
    finally:
        if env is not None:
            env.close()


if __name__ == "__main__":
    raise SystemExit(main())
