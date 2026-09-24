#!/usr/bin/env python3
"""Verify that CLI can attach to an official OSWorld .xlsx task over UNO."""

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


TASK_ID = "1273e544-688f-496b-8d89-3e0f40aa0606"
DOMAIN = "libreoffice_calc"
PROJECT = "/home/user/NetIncome.xlsx"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vm", required=True)
    args = parser.parse_args()

    with open(f"evaluation_examples/examples/{DOMAIN}/{TASK_ID}.json", encoding="utf-8") as handle:
        example = json.load(handle)
    cli_args = argparse.Namespace(agent="qwen", mode="CLI", cli_inject_file_paths=False)
    example = prepare_example_for_cli_mode(example, cli_args, DOMAIN)

    env = None
    try:
        env = DesktopEnv(
            path_to_vm=args.vm,
            provider_name="docker",
            headless=True,
            action_space="pyautogui",
            require_a11y_tree=False,
            enable_proxy=False,
            client_password="password",
        )
        env.reset(task_config=example)
        for command in (
            f"__CLI__:env LO_CLI_UNO_DEBUG=1 cli-anything-libreoffice --json --project {PROJECT} calc list-sheets",
            f"__CLI__:cli-anything-libreoffice --json --project {PROJECT} document save",
        ):
            _, result, text = _execute_cli_action(env, command, 180)
            print(f"CLI_RESULT {text}", flush=True)
            if not isinstance(result, dict) or result.get("returncode") != 0:
                return 2
        return 0
    finally:
        if env is not None:
            env.close()


if __name__ == "__main__":
    sys.exit(main())
