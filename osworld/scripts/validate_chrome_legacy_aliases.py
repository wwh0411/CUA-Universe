#!/usr/bin/env python3
"""Smoke-test historical Chrome CLI aliases in an isolated OSWorld Docker VM."""

import argparse
import json
import os
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from desktop_env.desktop_env import DesktopEnv
from lib_run_single import _execute_cli_action, _prepare_chrome_cli_binding
from mm_agents.qwen.actions import normalize_cli_command


# This official Chrome task launches Chrome and the 9222-to-1337 CDP bridge
# without a separate chrome_open_tabs Playwright setup step.
TASK_ID = "2ae9ba84-3a0d-4d4c-8338-3a1478dc5fe3"
COMMANDS = [
    "browser_google_search_in_page --limit 5 men's short-sleeve shirts",
    'google_open_in_app --query "men\'s large short sleeve shirts 50% off" --site macys.com',
    'browser_google_open_in_app "https://www.macys.com/shop/mens/clothing/shirts"',
    "browser_get_title",
    "google_chrome_open --settings-search Chrome UI",
    "cli_search_in_web_page --query chrome://settings/help",
    "cli_chrome_remote_debug",
    "browser_open chrome://flags/",
    "chrome_google_current_state",
]


def _chrome_ready(env) -> bool:
    result = _prepare_chrome_cli_binding(env)
    return result.get("returncode") == 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vm", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    task_path = os.path.join(REPO_ROOT, "evaluation_examples", "examples", "chrome", f"{TASK_ID}.json")
    with open(task_path, encoding="utf-8") as handle:
        task = json.load(handle)

    env = None
    results = []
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
        for attempt in range(3):
            env.reset(task_config=task)
            if _chrome_ready(env):
                break
            if attempt == 2:
                raise RuntimeError("Chrome task setup did not produce a reachable CDP page target")
            time.sleep(3)
        for original in COMMANDS:
            normalized = normalize_cli_command(original)
            executed, result, feedback = _execute_cli_action(env, f"__CLI__:{normalized}", timeout=60)
            returncode = result.get("returncode") if isinstance(result, dict) else None
            # grep may legitimately find no matching accessible text. Every other
            # command must complete successfully in the task's Chrome session.
            accepted = {0, 1} if original.startswith("browser_google_search_in_page") else {0}
            results.append(
                {
                    "original": original,
                    "normalized": normalized,
                    "executed": executed,
                    "returncode": returncode,
                    "feedback": feedback,
                    "passed": returncode in accepted,
                }
            )
    finally:
        if env is not None:
            env.close()

    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(results, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    failed = [result for result in results if not result["passed"]]
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
