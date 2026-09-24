from __future__ import annotations

import argparse
import datetime
import inspect
import json
import logging
import os
import shutil
import signal
import sys
import time
from multiprocessing import Manager, Process, current_process
from typing import Dict, List

# Add project root to path for imports when running from scripts/python.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

if os.path.exists(".env"):
    from dotenv import load_dotenv

    load_dotenv()

import lib_run_single
from desktop_env.desktop_env import DesktopEnv
from mm_agents.qwen import QwenAgent
try:
    from mm_agents.qwen.tool_loader import load_tools
except ModuleNotFoundError:
    def load_tools(tools_field, tool_definitions_dir=None):
        return []


active_environments = []
processes = []
is_terminating = False


def config() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run lightweight end-to-end evaluation with Qwen agents from mm_agents.qwen."
    )

    parser.add_argument("--path_to_vm", type=str, default=None)
    parser.add_argument("--headless", action="store_true", help="Run in headless machine")
    parser.add_argument("--action_space", type=str, default="pyautogui")
    parser.add_argument(
        "--observation_type",
        choices=["screenshot"],
        default="screenshot",
    )
    parser.add_argument("--sleep_after_execution", type=float, default=0.0)
    parser.add_argument("--max_steps", type=int, default=50)

    parser.add_argument("--test_config_base_dir", type=str, default="evaluation_examples")
    parser.add_argument("--examples_subdir", type=str, default="examples")
    parser.add_argument("--history_n", type=int, default=100)
    parser.add_argument(
        "--coord",
        type=str,
        choices=["absolute", "relative"],
        default="relative",
        help="Coordinate system for agent outputs",
    )
    parser.add_argument("--add_thought_prefix", action="store_true")
    parser.add_argument("--image_max", type=int, default=20)
    parser.add_argument("--fold_size", type=int, default=10)
    parser.add_argument(
        "--use_cli",
        action="store_true",
        help="Enable execute_cli tool calls for tasks that benefit from command-line actions.",
    )
    parser.add_argument(
        "--tool_definitions_dir",
        type=str,
        default=None,
        help="Directory containing CLI tool definition JSON files referenced by each task's tools field.",
    )
    parser.add_argument(
        "--cli_timeout",
        type=int,
        default=120,
        help="Timeout in seconds for each execute_cli command.",
    )
    parser.add_argument(
        "--enable_thinking",
        action="store_true",
        help="Enable model-side thinking. By default the runner sends enable_thinking=false in extra_body.",
    )

    parser.add_argument("--model", type=str, default="qwen-vl")
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--top_p", type=float, default=0.9)
    parser.add_argument("--max_tokens", type=int, default=32768)
    parser.add_argument("--base_url", type=str, default=None)
    parser.add_argument("--api_key", type=str, default=None)

    parser.add_argument("--domain", type=str, default="all")
    parser.add_argument("--test_all_meta_path", type=str, default="evaluation_examples/test_nogdrive.json")

    parser.add_argument("--result_dir", type=str, default="./results")
    parser.add_argument("--simple_path", action="store_true")
    parser.add_argument("--num_envs", type=int, default=1)
    parser.add_argument(
        "--log_level",
        type=str,
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        default="INFO",
    )

    parser.add_argument("--region", type=str, default="us-east-1")
    parser.add_argument(
        "--provider_name",
        type=str,
        default="docker",
        choices=["aws", "virtualbox", "vmware", "docker", "azure"],
    )
    parser.add_argument("--client_password", type=str, default="")
    parser.add_argument("--screen_width", type=int, default=1920)
    parser.add_argument("--screen_height", type=int, default=1080)
    parser.add_argument(
        "--use_public_ip",
        action="store_true",
        help="Use public IP for AWS VMs (required when driving from outside the VPC).",
    )
    parser.add_argument(
        "--enable_proxy",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable environment proxy support. Defaults to true for website tasks that require outbound access.",
    )

    return parser.parse_args()


args = config()

root_logger = logging.getLogger()
log_level = getattr(logging, args.log_level.upper())
root_logger.setLevel(log_level)

datetime_str = datetime.datetime.now().strftime("%Y%m%d@%H%M%S")
os.makedirs("logs", exist_ok=True)
file_handler = logging.FileHandler(os.path.join("logs", f"qwen-direct-{datetime_str}.log"), encoding="utf-8")
stdout_handler = logging.StreamHandler(sys.stdout)
file_handler.setLevel(logging.INFO)
stdout_handler.setLevel(log_level)
formatter = logging.Formatter(
    fmt=(
        "\x1b[1;33m[%(asctime)s \x1b[31m%(levelname)s "
        "\x1b[32m%(module)s/%(lineno)d-%(processName)s\x1b[1;33m] "
        "\x1b[0m%(message)s"
    )
)
file_handler.setFormatter(formatter)
stdout_handler.setFormatter(formatter)
root_logger.addHandler(file_handler)
root_logger.addHandler(stdout_handler)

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


def normalize_app_name(domain: str) -> str:
    value = (domain or "").strip()
    return APP_ALIASES.get(value, value)


def default_tools_for_domain(domain: str) -> List[str]:
    return APP_DEFAULT_TOOL_REGISTRIES.get(normalize_app_name(domain), [])


def cli_gui_sync_hint_for_domain(domain: str) -> str:
    return APP_CLI_GUI_SYNC_HINTS.get(normalize_app_name(domain), "")


def distribute_tasks(test_all_meta: Dict[str, List[str]]) -> List[tuple]:
    all_tasks = []
    for domain, examples in test_all_meta.items():
        for example_id in examples:
            all_tasks.append((domain, example_id))
    return all_tasks


def build_config_file_path(run_args: argparse.Namespace, domain: str, example_id: str) -> str:
    return os.path.join(
        run_args.test_config_base_dir,
        run_args.examples_subdir,
        domain,
        f"{example_id}.json",
    )


def build_example_result_dir(run_args: argparse.Namespace, domain: str, example_id: str) -> str:
    if run_args.simple_path:
        return os.path.join(run_args.result_dir, domain, example_id)
    return os.path.join(
        run_args.result_dir,
        run_args.action_space,
        run_args.observation_type,
        run_args.model,
        domain,
        example_id,
    )


def run_env_tasks(task_queue, run_args: argparse.Namespace, shared_scores: list):
    env = None
    try:
        region = run_args.region
        screen_size = (run_args.screen_width, run_args.screen_height)
        snapshot_name = "init_state"
        if run_args.provider_name == "aws":
            from desktop_env.providers.aws.manager import IMAGE_ID_MAP

            snapshot_name = IMAGE_ID_MAP[region].get(screen_size, IMAGE_ID_MAP[region][(1920, 1080)])

        env_kwargs = {
            "path_to_vm": run_args.path_to_vm,
            "action_space": run_args.action_space,
            "provider_name": run_args.provider_name,
            "region": region,
            "snapshot_name": snapshot_name,
            "screen_size": screen_size,
            "headless": run_args.headless,
            "os_type": "Ubuntu",
            "require_a11y_tree": False,
            "enable_proxy": run_args.enable_proxy,
            "client_password": run_args.client_password,
        }
        if "use_public_ip" in inspect.signature(DesktopEnv).parameters:
            env_kwargs["use_public_ip"] = run_args.use_public_ip
        elif run_args.use_public_ip:
            logger.warning("DesktopEnv does not support use_public_ip; ignoring --use_public_ip.")

        env = DesktopEnv(**env_kwargs)
        active_environments.append(env)
        logger.info("Created %s environment with enable_proxy=%s.", current_process().name, run_args.enable_proxy)

        agent_kwargs = {
            "model": run_args.model,
            "max_tokens": run_args.max_tokens,
            "top_p": run_args.top_p,
            "temperature": run_args.temperature,
            "action_space": run_args.action_space,
            "observation_type": run_args.observation_type,
            "coordinate_type": run_args.coord,
            "add_thought_prefix": run_args.add_thought_prefix,
            "history_n": run_args.history_n,
            "image_max": run_args.image_max,
            "fold_size": run_args.fold_size,
            "enable_thinking": run_args.enable_thinking,
            "base_url": run_args.base_url,
            "api_key": run_args.api_key,
        }
        if run_args.use_cli:
            agent_kwargs["use_cli"] = True
        agent = QwenAgent(**agent_kwargs)

        logger.info("Process %s started with mm_agents.qwen.QwenAgent.", current_process().name)

        while True:
            try:
                item = task_queue.get(timeout=5)
            except Exception:
                break

            domain, example_id = item
            config_file = build_config_file_path(run_args, domain, example_id)

            with open(config_file, "r", encoding="utf-8") as file_obj:
                example = json.load(file_obj)

            if run_args.use_cli:
                agent.cli_gui_sync_hint = cli_gui_sync_hint_for_domain(domain)
                tools_field = example.get("tools") or default_tools_for_domain(domain)
                try:
                    agent.cli_tools = load_tools(tools_field, run_args.tool_definitions_dir) if tools_field else []
                except Exception as exc:
                    logger.warning(
                        "Failed to load CLI tools for %s/%s from %s: %s. Falling back to generic execute_cli.",
                        domain,
                        example_id,
                        run_args.tool_definitions_dir,
                        exc,
                    )
                    agent.cli_tools = []
                    agent.cli_gui_sync_hint = ""
            else:
                agent.use_cli = False
                agent.cli_tools = []
                agent.cli_gui_sync_hint = ""

            logger.info("[%s][Domain]: %s", current_process().name, domain)
            logger.info("[%s][Example ID]: %s", current_process().name, example_id)
            logger.info("[%s][Proxy]: %s", current_process().name, run_args.enable_proxy)
            logger.info("[%s][Instruction]: %s", current_process().name, example["instruction"])

            example_result_dir = build_example_result_dir(run_args, domain, example_id)
            os.makedirs(example_result_dir, exist_ok=True)

            try:
                lib_run_single.run_single_example(
                    agent,
                    env,
                    example,
                    run_args.max_steps,
                    example["instruction"],
                    run_args,
                    example_result_dir,
                    shared_scores,
                )
            except Exception as exc:
                import traceback

                logger.error("Exception in %s %s/%s: %s", current_process().name, domain, example_id, exc)
                logger.error(traceback.format_exc())
                try:
                    env.controller.end_recording(os.path.join(example_result_dir, "recording.mp4"))
                except Exception:
                    pass
                with open(os.path.join(example_result_dir, "traj.jsonl"), "a", encoding="utf-8") as file_obj:
                    file_obj.write(json.dumps({"Error": f"{domain}/{example_id} - {exc}"}, ensure_ascii=False))
                    file_obj.write("\n")
    finally:
        logger.info("%s cleaning up environment...", current_process().name)
        try:
            if env:
                env.close()
        except Exception:
            pass


def signal_handler(signum, frame):
    global is_terminating, active_environments, processes
    if is_terminating:
        return
    is_terminating = True
    logger.info("Received signal %s. Gracefully shutting down...", signum)

    for env in active_environments:
        try:
            env.close()
        except Exception:
            pass

    for process in processes:
        if process.is_alive():
            try:
                process.terminate()
            except Exception:
                pass

    time.sleep(1)
    logger.info("Shutdown complete. Exiting.")
    sys.exit(0)


def test(run_args: argparse.Namespace, test_all_meta: Dict[str, List[str]]) -> None:
    global processes

    logger.info("Args: %s", run_args)
    all_tasks = distribute_tasks(test_all_meta)
    logger.info("Total tasks: %d", len(all_tasks))

    if not all_tasks:
        logger.info("No tasks to run.")
        return

    with Manager() as manager:
        shared_scores = manager.list()
        task_queue = manager.Queue()
        for item in all_tasks:
            task_queue.put(item)

        processes = []
        for idx in range(run_args.num_envs):
            process = Process(
                target=run_env_tasks,
                args=(task_queue, run_args, shared_scores),
                name=f"EnvProcess-{idx + 1}",
            )
            process.daemon = True
            process.start()
            processes.append(process)
            logger.info("Started process %s with PID %s", process.name, process.pid)

        all_tasks_assigned_logged = False
        while True:
            alive_count = 0
            for idx, process in enumerate(processes):
                if not process.is_alive():
                    if task_queue.empty():
                        logger.info("Process %s exited after task queue was drained.", process.name)
                        continue
                    logger.warning("Process %s died with pending tasks, restarting...", process.name)
                    new_process = Process(
                        target=run_env_tasks,
                        args=(task_queue, run_args, shared_scores),
                        name=f"EnvProcess-Restart-{idx + 1}",
                    )
                    new_process.daemon = True
                    new_process.start()
                    processes[idx] = new_process
                    logger.info("Restarted process %s with PID %s", new_process.name, new_process.pid)
                else:
                    alive_count += 1

            if task_queue.empty():
                if alive_count == 0:
                    logger.info("All workers exited after completing assigned tasks.")
                    break
                if not all_tasks_assigned_logged:
                    logger.info("All tasks have been assigned; waiting for active workers to finish.")
                    all_tasks_assigned_logged = True
            elif alive_count == 0:
                logger.error("All processes died with pending tasks, exiting.")
                break
            time.sleep(5)

        for process in processes:
            process.join()

        scores = list(shared_scores)
        logger.info("Average score: %s", (sum(scores) / len(scores)) if scores else 0)


def get_unfinished(
    action_space: str,
    use_model: str,
    observation_type: str,
    result_dir: str,
    total_file_json: Dict[str, List[str]],
    simple_path: bool = False,
) -> Dict[str, List[str]]:
    if simple_path:
        target_dir = result_dir
    else:
        target_dir = os.path.join(result_dir, action_space, observation_type, use_model)

    if not os.path.exists(target_dir):
        return total_file_json

    finished: Dict[str, List[str]] = {}
    for domain in os.listdir(target_dir):
        domain_path = os.path.join(target_dir, domain)
        if not os.path.isdir(domain_path):
            continue

        finished[domain] = []
        for example_id in os.listdir(domain_path):
            example_path = os.path.join(domain_path, example_id)
            if not os.path.isdir(example_path):
                continue
            if os.path.exists(os.path.join(example_path, "result.txt")):
                finished[domain].append(example_id)
                continue

            for item in os.listdir(example_path):
                item_path = os.path.join(example_path, item)
                try:
                    if os.path.isdir(item_path):
                        shutil.rmtree(item_path)
                    else:
                        os.remove(item_path)
                except Exception:
                    pass

    if not finished:
        return total_file_json

    remaining = {}
    for domain, examples in total_file_json.items():
        done_ids = set(finished.get(domain, []))
        left = [example_id for example_id in examples if example_id not in done_ids]
        if left:
            remaining[domain] = left
    return remaining


def get_result(action_space: str, use_model: str, observation_type: str, result_dir: str, simple_path: bool = False):
    if simple_path:
        target_dir = result_dir
    else:
        target_dir = os.path.join(result_dir, action_space, observation_type, use_model)

    if not os.path.exists(target_dir):
        print("New experiment, no result yet.")
        return None

    all_result = []
    for domain in os.listdir(target_dir):
        domain_path = os.path.join(target_dir, domain)
        if not os.path.isdir(domain_path):
            continue
        for example_id in os.listdir(domain_path):
            example_path = os.path.join(domain_path, example_id)
            if not os.path.isdir(example_path):
                continue
            result_file = os.path.join(example_path, "result.txt")
            if not os.path.exists(result_file):
                continue
            try:
                with open(result_file, "r", encoding="utf-8") as file_obj:
                    all_result.append(float(file_obj.read()))
            except Exception:
                all_result.append(0.0)

    if not all_result:
        print("New experiment, no result yet.")
        return None

    print("Current Success Rate:", sum(all_result) / len(all_result) * 100, "%")
    return all_result


if __name__ == "__main__":
    os.environ["TOKENIZERS_PARALLELISM"] = "false"

    if args.base_url:
        os.environ["OPENAI_BASE_URL"] = args.base_url
    if args.api_key:
        os.environ["OPENAI_API_KEY"] = args.api_key

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    if args.simple_path:
        path_to_args = os.path.join(args.result_dir, "args.json")
    else:
        path_to_args = os.path.join(args.result_dir, args.action_space, args.observation_type, args.model, "args.json")

    os.makedirs(os.path.dirname(path_to_args), exist_ok=True)
    with open(path_to_args, "w", encoding="utf-8") as file_obj:
        json.dump(vars(args), file_obj, indent=2, ensure_ascii=False)

    with open(args.test_all_meta_path, "r", encoding="utf-8") as file_obj:
        test_all_meta = json.load(file_obj)

    if args.domain != "all":
        test_all_meta = {args.domain: test_all_meta[args.domain]}

    test_file_list = get_unfinished(
        args.action_space,
        args.model,
        args.observation_type,
        args.result_dir,
        test_all_meta,
        simple_path=args.simple_path,
    )

    left_info = ""
    for domain, examples in test_file_list.items():
        left_info += f"{domain}: {len(examples)}\n"
    logger.info("Left tasks:\n%s", left_info)
    get_result(args.action_space, args.model, args.observation_type, args.result_dir, simple_path=args.simple_path)

    test(args, test_file_list)
