"""Official OSWorld regression check for the live Impress CLI backend."""

import argparse
import json
import os
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from desktop_env.desktop_env import DesktopEnv
from lib_run_single import _execute_cli_action

# run_multienv currently parses argv at import time. Keep its parser from
# consuming this standalone regression check's arguments.
_validation_argv = sys.argv[:]
sys.argv = [sys.argv[0]]
from scripts.python.run_multienv import prepare_example_for_cli_mode
sys.argv = _validation_argv


TASK_ID = "73c99fb9-f828-43ce-b87a-01dc07faa224"
DOMAIN = "libreoffice_impress"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vm", required=True)
    parser.add_argument("--gui-text-edit", action="store_true")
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
            enable_proxy=True,
            client_password="password",
        )
        env.reset(task_config=example)
        _, result, text = _execute_cli_action(
            env,
            "__CLI__:cli-anything-libreoffice --project /home/user/Desktop/109_4.pptx impress list-slides"
            if args.gui_text_edit
            else "__CLI__:cli-anything-libreoffice --project /home/user/Desktop/109_4.pptx "
            "impress set-content 1 --content Page\\ 1",
            180,
        )
        print(f"CLI_RESULT {text}", flush=True)
        if not isinstance(result, dict) or result.get("returncode") != 0:
            return 2
        if args.gui_text_edit:
            # Select the live body placeholder with UNO, then use the same
            # GUI text entry path as an OSWorld user action.
            guest_script = """import sys
sys.path.insert(0, '/usr/lib/python3/dist-packages')
import uno
ctx = uno.getComponentContext()
resolver = ctx.ServiceManager.createInstanceWithContext('com.sun.star.bridge.UnoUrlResolver', ctx)
remote = resolver.resolve('uno:socket,host=localhost,port=2002;urp;StarOffice.ComponentContext')
desktop = remote.ServiceManager.createInstanceWithContext('com.sun.star.frame.Desktop', remote)
target = uno.systemPathToFileUrl('/home/user/Desktop/109_4.pptx')
enum = desktop.getComponents().createEnumeration()
doc = None
while enum.hasMoreElements():
    candidate = enum.nextElement()
    if candidate.getURL() == target:
        doc = candidate
        break
if doc is None:
    raise RuntimeError('target presentation is not open')
page = doc.DrawPages.getByIndex(1)
controller = doc.getCurrentController()
controller.setCurrentPage(page)
controller.select(page.getByIndex(1))
"""
            gui_result = env.controller.run_bash_script(
                "python3 -c " + shlex.quote(guest_script), timeout=60
            )
            print(f"GUI_EDIT_RESULT {gui_result}", flush=True)
            if not isinstance(gui_result, dict) or gui_result.get("returncode") != 0:
                return 4
            key_result = env.controller.run_bash_script(
                "python3 -c "
                + shlex.quote(
                    "import pyautogui, time; "
                    "time.sleep(1); pyautogui.press('f2'); time.sleep(1); "
                    "pyautogui.hotkey('ctrl', 'a'); pyautogui.write('Page 1'); "
                    "pyautogui.hotkey('ctrl', 's'); time.sleep(2)"
                ),
                timeout=60,
            )
            print(f"GUI_KEY_RESULT {key_result}", flush=True)
            if not isinstance(key_result, dict) or key_result.get("returncode") != 0:
                return 5
        score = env.evaluate()
        print(f"EVALUATOR {score}", flush=True)
        return 0 if score == 1.0 else 3
    finally:
        if env is not None:
            env.close()


if __name__ == "__main__":
    sys.exit(main())
