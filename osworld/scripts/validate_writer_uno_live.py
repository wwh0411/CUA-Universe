#!/usr/bin/env python3
"""Smoke test live Writer CLI operations against an official OSWorld setup."""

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

DOMAIN = "libreoffice_writer"
TASK_ID = "8472fece-c7dd-4241-8d65-9b3cd1a0b568"
PROJECT = "/home/user/Desktop/Dolch_Sight_Words_Primer.docx"


def run_cli(env, command: str) -> None:
    _, result, text = _execute_cli_action(env, f"__CLI__:{command}", 180)
    print(f"CLI_RESULT {text}", flush=True)
    if not isinstance(result, dict) or result.get("returncode") != 0:
        raise RuntimeError(f"CLI command failed: {command}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vm", required=True)
    args = parser.parse_args()
    with open(f"evaluation_examples/examples/{DOMAIN}/{TASK_ID}.json", encoding="utf-8") as handle:
        example = json.load(handle)
    example = prepare_example_for_cli_mode(
        example, argparse.Namespace(agent="qwen", mode="CLI", cli_inject_file_paths=False), DOMAIN
    )
    env = None
    try:
        env = DesktopEnv(path_to_vm=args.vm, provider_name="docker", headless=True,
                         action_space="pyautogui", require_a11y_tree=False,
                         enable_proxy=False, client_password="password")
        env.reset(task_config=example)
        run_cli(env, f"cli-anything-libreoffice --project {PROJECT} writer table-list")
        run_cli(env, f"cli-anything-libreoffice --project {PROJECT} writer add-paragraph --text 'UNO smoke' --position 0")
        return 0
    finally:
        if env is not None:
            env.close()


if __name__ == "__main__":
    raise SystemExit(main())
