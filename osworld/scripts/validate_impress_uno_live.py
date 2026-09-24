#!/usr/bin/env python3
"""Smoke test that a setup-opened PPTX is visible to the live UNO CLI."""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from desktop_env.desktop_env import DesktopEnv
from lib_run_single import _execute_cli_action

_argv = sys.argv[:]
sys.argv = [sys.argv[0]]
from scripts.python.run_multienv import prepare_example_for_cli_mode
sys.argv = _argv

DOMAIN = "libreoffice_impress"
TASK_ID = "08aced46-45a2-48d7-993b-ed3fb5b32302"
PROJECT = "/home/user/Desktop/22_6.pptx"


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
        _, result, text = _execute_cli_action(
            env, f"__CLI__:cli-anything-libreoffice --project {PROJECT} impress list-slides", 180
        )
        print(f"CLI_RESULT {text}", flush=True)
        if not isinstance(result, dict) or result.get("returncode") != 0:
            return 2
        _, result, text = _execute_cli_action(
            env, f"__CLI__:cli-anything-libreoffice --project {PROJECT} document save", 180
        )
        print(f"SAVE_RESULT {text}", flush=True)
        return 0 if isinstance(result, dict) and result.get("returncode") == 0 else 3
    finally:
        if env is not None:
            env.close()


if __name__ == "__main__":
    raise SystemExit(main())
