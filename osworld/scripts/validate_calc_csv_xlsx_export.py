#!/usr/bin/env python3
"""Official OSWorld regression check for Calc .xlsx -> CSV CLI export."""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from desktop_env.desktop_env import DesktopEnv
from lib_run_single import _execute_cli_action

_validation_argv = sys.argv[:]
sys.argv = [sys.argv[0]]
from scripts.python.run_multienv import prepare_example_for_cli_mode
sys.argv = _validation_argv


TASK_ID = "3aaa4e37-dc91-482e-99af-132a612d40f3"
DOMAIN = "libreoffice_calc"
PROJECT = "/home/user/Export_Calc_to_CSV.xlsx"
OUTPUT = "/home/user/Export_Calc_to_CSV.csv"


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
        _, result, text = _execute_cli_action(
            env,
            f"__CLI__:cli-anything-libreoffice --project {PROJECT} export render {OUTPUT} --preset csv --overwrite",
            180,
        )
        print(f"CLI_RESULT {text}", flush=True)
        if not isinstance(result, dict) or result.get("returncode") != 0:
            return 2
        csv_result = env.controller.run_bash_script(f"test -s {OUTPUT} && cat {OUTPUT}", timeout=60)
        print(f"CSV_RESULT {csv_result}", flush=True)
        if not isinstance(csv_result, dict) or csv_result.get("returncode") != 0:
            return 3
        score = env.evaluate()
        print(f"EVALUATOR {score}", flush=True)
        return 0 if score == 1.0 else 4
    finally:
        if env is not None:
            env.close()


if __name__ == "__main__":
    sys.exit(main())
