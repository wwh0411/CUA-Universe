"""Minimal CLI entry for file-based synthesis (multi-app)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent))


DEFAULT_APP_DESCRIPTION = "Blender 3D editor for file-based GUI task synthesis"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="", help="Optional YAML config file.")
    parser.add_argument(
        "--manifest",
        required=True,
        help="Path to the seed manifest JSON file.",
    )
    parser.add_argument(
        "--seed-id",
        default="",
        help="Optional seed_id to inspect.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="How many seeds to print in summary mode.",
    )
    parser.add_argument(
        "--mode",
        choices=["summary", "task-package", "full-pipeline", "split-pipeline", "evaluate-stages"],
        default="summary",
        help="summary: print manifest summary; task-package/full-pipeline: run synthesis for one seed.",
    )
    parser.add_argument("--app-name", default="auto", help="Application adapter name, e.g. blender, drawio, or auto.")
    parser.add_argument("--explore-manifest", default="", help="Manifest for explore seeds in split-pipeline mode.")
    parser.add_argument("--setup-manifest", default="", help="Manifest for setup seeds in split-pipeline mode.")
    parser.add_argument("--qcow2-path", default="", help="qcow2 path for parallel Docker exploration in split-pipeline mode.")
    parser.add_argument("--goals", nargs="*", default=None, help="Exploration goals for split-pipeline mode.")
    parser.add_argument("--chain-score-threshold", type=float, default=7.0, help="Minimum LLM score for a chain to be selected for a setup seed.")
    parser.add_argument("--min-tools-per-chain", type=int, default=2, help="Min tools per synthesized chain in split-pipeline mode.")
    parser.add_argument("--max-tools-per-chain", type=int, default=4, help="Max tools per synthesized chain in split-pipeline mode.")
    parser.add_argument("--max-candidate-chains", type=int, default=25, help="How many candidate tool chains to construct globally.")
    parser.add_argument("--disable-llm-chain-selection", action="store_true", default=False, help="Disable LLM-based chain selection and fall back to scored trajectory order.")
    parser.add_argument("--task-support-max-images", type=int, default=4, help="Max support screenshots to pass into task synthesis per chain; 0 disables screenshot grounding.")
    parser.add_argument("--task-support-max-actions", type=int, default=0, help="Max support exploration actions to pass into task synthesis per chain; 0 disables action grounding.")
    parser.add_argument("--max-parallel-explore-jobs", type=int, default=0, help="Run explore jobs in waves of at most this many Docker VMs; 0 means all jobs at once.")
    parser.add_argument("--explore-startup-retries", type=int, default=2, help="How many times to retry a failed Docker explore wave before aborting.")
    parser.add_argument("--explore-vm-ready-timeout", type=int, default=420, help="Seconds to wait for each Docker-backed explore VM to become ready.")
    parser.add_argument("--enable-cli-planning", action="store_true", default=False, help="Enable the optional CLI planning rewrite stage after task synthesis.")
    parser.add_argument("--enable-agent-validation", action="store_true", default=False, help="Run real-agent rollout validation on synthesized tasks.")
    parser.add_argument("--enable-setup-verification", action="store_true", default=False, help="Run setup review agent to verify task feasibility.")
    parser.add_argument("--validation-vm-ip", default="", help="Existing VM IP/host for remote agent validation.")
    parser.add_argument("--validation-server-port", type=int, default=5000, help="Server port for remote agent validation.")
    parser.add_argument("--validation-chromium-port", type=int, default=9222, help="Chromium port for remote agent validation.")
    parser.add_argument("--validation-vnc-port", type=int, default=8006, help="VNC port for remote agent validation.")
    parser.add_argument("--validation-web-port", type=int, default=8080, help="Web/VLC port for remote agent validation.")
    parser.add_argument("--validation-qcow2-path", default="", help="If set, start a fresh managed qcow2 VM per validated task.")
    parser.add_argument("--validation-output-dir", default="", help="Directory for real-agent rollout validation outputs.")
    parser.add_argument("--validation-max-steps", type=int, default=5, help="Max agent steps during rollout validation.")
    parser.add_argument("--validation-sleep-after-step", type=float, default=2.0, help="Sleep after each rollout step.")
    parser.add_argument(
        "--tool-chain-file",
        default="",
        help="Tool chain JSON used by task-package mode.",
    )
    parser.add_argument(
        "--app-description",
        default=DEFAULT_APP_DESCRIPTION,
        help="App description passed into prompts.",
    )
    parser.add_argument("--model-name", default="", help="LLM model name.")
    parser.add_argument("--base-url", default="", help="OpenAI-compatible API base URL.")
    parser.add_argument("--api-key", default="", help="API key.")
    parser.add_argument("--vm-ip", default="", help="OSWorld VM IP for live capture.")
    parser.add_argument("--server-port", type=int, default=5000, help="OSWorld VM HTTP server port.")
    parser.add_argument("--image-dir", default="", help="Existing screenshot directory for offline mode.")
    parser.add_argument("--log-dir", default="", help="Directory for stage logs.")
    parser.add_argument("--output-dir", default="", help="Optional directory to materialize task package artifacts.")
    parser.add_argument("--run-dir", default="", help="Existing run directory to evaluate in evaluate-stages mode.")
    parser.add_argument("--resume-from-tool-pool", default="", help="Path to existing tool pool JSON; skip explore+dedup, resume from trajectory generation.")
    parser.add_argument("--report-file", default="", help="Optional .json or .md output for evaluate-stages mode.")
    parser.add_argument("--num-screenshots", type=int, default=12, help="Screenshot count for live capture.")
    parser.add_argument("--window-size", type=int, default=4, help="Window size for tool fabrication.")
    parser.add_argument("--window-stride", type=int, default=0, help="Window stride (0 = same as window-size, i.e. no overlap).")
    parser.add_argument("--score-threshold", type=float, default=6.0, help="Tool filter threshold.")
    parser.add_argument("--task-tool-count", type=int, default=2, help="How many tools to keep in the final chain.")
    return parser.parse_args()


def _load_config(path: str) -> dict:
    import yaml

    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _resolve(cfg: dict, key: str, *env_vars: str, default=None):
    value = cfg.get(key)
    if value:
        return value
    for var in env_vars:
        value = os.environ.get(var)
        if value:
            return value
    return default


def _select_seed(seeds: list[SeedRecord], seed_id: str) -> SeedRecord:
    for seed in seeds:
        if seed.seed_id == seed_id:
            return seed
    raise KeyError(f"seed_id not found: {seed_id}")


def _run_from_config(config_path: str) -> int:
    from loguru import logger as _logger
    from rich.console import Console
    from task_weave.synthesis.adapters import get_adapter
    from task_weave.synthesis.explore.goals import DEFAULT_GOAL_ORDER
    from task_weave.synthesis.multi_seed import run_split_seed_pipeline
    from task_weave.synthesis.seed_manifest import load_seed_manifest

    cfg = _load_config(config_path)
    console = Console()

    # Setup global file log
    log_dir = cfg.get("log_dir", ".")
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    log_path = Path(log_dir) / "pipeline.log"
    _logger.add(str(log_path), level="INFO", format="{time:YYYY-MM-DD HH:mm:ss} | {level:<7} | {message}", rotation=None)
    _logger.info(f"Pipeline log: {log_path}")

    model_name = _resolve(cfg, "model_name", "MODEL_NAME")
    if not model_name:
        raise SystemExit("model_name not set in config or MODEL_NAME")
    api_key = _resolve(cfg, "api_key", "KIMI_API_KEY", "OPENAI_API_KEY")
    base_url = _resolve(cfg, "base_url", "OPENAI_BASE_URL")
    if not api_key:
        raise SystemExit("api_key not set in config or environment")

    mode = cfg.get("mode", "split-pipeline")
    if mode != "split-pipeline":
        raise SystemExit("Config mode currently supports split-pipeline only")

    explore_manifest = _resolve(cfg, "explore_manifest", "EXPLORE_MANIFEST")
    setup_manifest = _resolve(cfg, "setup_manifest", "SETUP_MANIFEST")
    if not explore_manifest or not setup_manifest:
        raise SystemExit(
            "explore_manifest and setup_manifest must be set in config or via "
            "EXPLORE_MANIFEST and SETUP_MANIFEST"
        )
    explore_seeds = load_seed_manifest(explore_manifest)
    setup_seeds = load_seed_manifest(setup_manifest)

    # Load app adapter (defaults to "blender" for backward compat)
    app_name = cfg.get("app_name", "blender")
    adapter = get_adapter(app_name)
    default_app_desc = adapter.get_app_description()

    result = run_split_seed_pipeline(
        explore_seeds=explore_seeds,
        setup_seeds=setup_seeds,
        app_description=cfg.get("app_description", default_app_desc),
        adapter=adapter,
        model_name=model_name,
        api_key=api_key,
        base_url=base_url,
        qcow2_path=_resolve(cfg, "qcow2_path", "QCOW2_PATH"),
        vm_ip=cfg.get("vm_ip") or None,
        server_port=int(cfg.get("server_port", 5000)),
        exploration_goals=cfg.get("goals") or list(DEFAULT_GOAL_ORDER),
        num_screenshots=int(cfg.get("num_screenshots", 6)),
        window_size=int(cfg.get("window_size", 4)),
        window_stride=int(cfg.get("window_stride", 2)) if cfg.get("window_stride") else None,
        score_threshold=float(cfg.get("score_threshold", 6.0)),
        chain_score_threshold=float(cfg.get("chain_score_threshold", 7.0)),
        trajectory_score_threshold=float(cfg.get("trajectory_score_threshold", 6.0)),
        trajectory_llm_ratio=float(cfg.get("trajectory_llm_ratio", 0.6)),
        min_tools_per_chain=int(cfg.get("min_tools_per_chain", 2)),
        max_tools_per_chain=int(cfg.get("max_tools_per_chain", 4)),
        max_candidate_chains=int(cfg.get("max_candidate_chains", 10)),
        trajectory_generation_count=int(cfg.get("trajectory_generation_count", cfg.get("max_candidate_chains", 10))),
        use_llm_chain_selection=bool(cfg.get("use_llm_chain_selection", True)),
        task_support_max_images=int(cfg.get("task_support_max_images", 4)),
        task_support_max_actions=int(cfg.get("task_support_max_actions", 0)),
        max_parallel_explore_jobs=int(cfg.get("max_parallel_explore_jobs", 0)) or None,
        max_parallel_synthesis_jobs=int(cfg.get("max_parallel_synthesis_jobs", 0)) or None,
        max_parallel_verification_jobs=int(cfg.get("max_parallel_verification_jobs", 0)) or None,
        explore_startup_retries=int(cfg.get("explore_startup_retries", 2)),
        explore_vm_ready_timeout=int(cfg.get("explore_vm_ready_timeout", 420)),
        enable_cli_planning=bool(cfg.get("enable_cli_planning", False)),
        enable_agent_validation=bool(cfg.get("enable_agent_validation", False)),
        enable_setup_verification=bool(cfg.get("enable_setup_verification", False)),
        tasks_per_seed=int(cfg.get("tasks_per_seed", 0)) or None,
        validation_vm_ip=cfg.get("validation_vm_ip") or None,
        validation_server_port=int(cfg.get("validation_server_port", 5000)),
        validation_chromium_port=int(cfg.get("validation_chromium_port", 9222)),
        validation_vnc_port=int(cfg.get("validation_vnc_port", 8006)),
        validation_web_port=int(cfg.get("validation_web_port", 8080)),
        validation_qcow2_path=_resolve(cfg, "validation_qcow2_path", "VALIDATION_QCOW2_PATH"),
        validation_output_dir=cfg.get("validation_output_dir"),
        validation_max_steps=int(cfg.get("validation_max_steps", 5)),
        validation_sleep_after_step=float(cfg.get("validation_sleep_after_step", 2.0)),
        log_dir=_resolve(cfg, "log_dir", "ROLLOUT_LOG_DIR"),
        output_dir=_resolve(cfg, "output_dir", "ROLLOUT_OUTPUT_DIR"),
        resume_from_tool_pool=cfg.get("resume_from_tool_pool") or None,
        resume_from_candidate_chains=cfg.get("resume_from_candidate_chains") or None,
        explore_only=bool(cfg.get("explore_only", False)),
        console=console,
        temperature=float(cfg.get("temperature", 0.7)),
        max_tokens=int(cfg.get("max_tokens", 32768)),
    )
    print(json.dumps({
        "explore_runs": len(result["explore_runs"]),
        "tool_pool": len(result["tool_pool"]),
        "candidate_tool_chains": len(result["candidate_tool_chains"]),
        "synthesized_tasks": len(result["synthesized_tasks"]),
        "agent_validation_results": len(result.get("agent_validation_results", [])),
        "run_dir": result["run_dir"],
    }, indent=2, ensure_ascii=False))
    return 0


def main() -> int:
    args = parse_args()
    if args.config:
        return _run_from_config(args.config)

    from rich.console import Console
    from task_weave.synthesis.adapters import get_adapter
    from task_weave.synthesis.synthesize.artifact import materialize_task_package
    from task_weave.synthesis.synthesize.evaluation import evaluate_run_dir, render_markdown_report
    from task_weave.synthesis.runners.run import run_file_based_pipeline
    from task_weave.synthesis.seed_manifest import load_seed_manifest

    manifest_path = Path(args.manifest)
    seeds = load_seed_manifest(manifest_path)
    app_name = args.app_name
    if app_name == "auto":
        formats = {seed.format.lower() for seed in seeds}
        if formats and formats <= {"ods", "xlsx", "xls", "csv"}:
            app_name = "libreoffice_calc"
        elif formats & {"odt", "ods", "odp", "docx", "xlsx", "pptx", "csv"}:
            app_name = "libreoffice"
        elif "drawio" in formats:
            app_name = "drawio"
        else:
            app_name = "blender"
    adapter = get_adapter(app_name)
    app_description = (
        adapter.get_app_description()
        if args.app_description == DEFAULT_APP_DESCRIPTION and app_name != "blender"
        else args.app_description
    )

    if args.mode == "summary":
        if args.seed_id:
            seed = _select_seed(seeds, args.seed_id)
            print(json.dumps(seed.to_dict(), indent=2, ensure_ascii=False))
            return 0
        summary = {
            "manifest": str(manifest_path),
            "seed_count": len(seeds),
            "formats": sorted({seed.format for seed in seeds}),
            "downloaded": sum(1 for seed in seeds if seed.downloaded),
            "existing_files": sum(1 for seed in seeds if seed.exists()),
            "sample_seeds": [seed.to_dict() for seed in seeds[: args.limit]],
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    if args.mode == "split-pipeline":
        if not args.explore_manifest or not args.setup_manifest:
            raise SystemExit("--explore-manifest and --setup-manifest are required for split-pipeline mode")
        explore_seeds = load_seed_manifest(args.explore_manifest)
        setup_seeds = load_seed_manifest(args.setup_manifest)
        console = Console()
        result = run_split_seed_pipeline(
            explore_seeds=explore_seeds,
            setup_seeds=setup_seeds,
            app_description=app_description,
            adapter=adapter,
            model_name=args.model_name,
            api_key=args.api_key,
            base_url=args.base_url or None,
            qcow2_path=args.qcow2_path or None,
            vm_ip=args.vm_ip or None,
            server_port=args.server_port,
            exploration_goals=args.goals or list(DEFAULT_GOAL_ORDER),
            num_screenshots=args.num_screenshots,
            window_size=args.window_size,
            window_stride=args.window_stride or None,
            score_threshold=args.score_threshold,
            chain_score_threshold=args.chain_score_threshold,
            trajectory_score_threshold=args.chain_score_threshold,
            min_tools_per_chain=args.min_tools_per_chain,
            max_tools_per_chain=args.max_tools_per_chain,
            max_candidate_chains=args.max_candidate_chains,
            use_llm_chain_selection=not args.disable_llm_chain_selection,
            task_support_max_images=args.task_support_max_images,
            task_support_max_actions=args.task_support_max_actions,
            max_parallel_explore_jobs=args.max_parallel_explore_jobs or None,
            explore_startup_retries=args.explore_startup_retries,
            explore_vm_ready_timeout=args.explore_vm_ready_timeout,
            enable_cli_planning=args.enable_cli_planning,
            enable_agent_validation=args.enable_agent_validation,
            enable_setup_verification=args.enable_setup_verification,
            validation_vm_ip=args.validation_vm_ip or None,
            validation_server_port=args.validation_server_port,
            validation_chromium_port=args.validation_chromium_port,
            validation_vnc_port=args.validation_vnc_port,
            validation_web_port=args.validation_web_port,
            validation_qcow2_path=args.validation_qcow2_path or None,
            validation_output_dir=args.validation_output_dir or None,
            validation_max_steps=args.validation_max_steps,
            validation_sleep_after_step=args.validation_sleep_after_step,
            log_dir=args.log_dir or None,
            output_dir=args.output_dir or None,
            resume_from_tool_pool=args.resume_from_tool_pool or None,
            explore_only=False,
            console=console,
        )
        print(json.dumps({
            "explore_runs": len(result["explore_runs"]),
            "tool_pool": len(result["tool_pool"]),
            "candidate_tool_chains": len(result["candidate_tool_chains"]),
            "synthesized_tasks": len(result["synthesized_tasks"]),
            "agent_validation_results": len(result.get("agent_validation_results", [])),
            "run_dir": result["run_dir"],
        }, indent=2, ensure_ascii=False))
        return 0

    if args.mode == "evaluate-stages":
        if not args.run_dir:
            raise SystemExit("--run-dir is required for evaluate-stages mode")
        report = evaluate_run_dir(args.run_dir)
        if args.report_file:
            report_path = Path(args.report_file)
            report_path.parent.mkdir(parents=True, exist_ok=True)
            if report_path.suffix.lower() == ".md":
                report_path.write_text(render_markdown_report(report), encoding="utf-8")
            else:
                report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    if not args.seed_id:
        raise SystemExit("--seed-id is required for task-package and full-pipeline modes")

    seed = _select_seed(seeds, args.seed_id)
    console = Console()

    if args.mode == "task-package":
        if not args.tool_chain_file:
            raise SystemExit("--tool-chain-file is required for task-package mode")
        tool_chain = json.loads(Path(args.tool_chain_file).read_text(encoding="utf-8"))
        from task_weave.synthesis.synthesize.pipeline import run_task_package_for_seed

        result = run_task_package_for_seed(
            seed=seed,
            tool_chain=tool_chain,
            model_name=args.model_name,
            base_url=args.base_url,
            api_key=args.api_key,
            adapter=adapter,
            app_description=app_description,
            console=console,
        )
        if args.output_dir and result.get("task_package"):
            task_dir = materialize_task_package(result["task_package"], seed, args.output_dir, adapter=adapter)
        else:
            task_dir = None
        print(json.dumps({
            "seed_id": seed.seed_id,
            "task_package": result.get("task_package", {}),
            "task_package_errors": result.get("task_package_errors", []),
            "task_package_warnings": result.get("task_package_warnings", []),
            "task_dir": str(task_dir) if task_dir else "",
        }, indent=2, ensure_ascii=False))
        return 0

    result = run_file_based_pipeline(
        seed=seed,
        app_description=app_description,
        adapter=adapter,
        model_name=args.model_name,
        api_key=args.api_key,
        base_url=args.base_url,
        vm_ip=args.vm_ip or None,
        server_port=args.server_port,
        image_dir=args.image_dir or None,
        num_screenshots=args.num_screenshots,
        window_size=args.window_size,
        window_stride=args.window_stride or None,
        score_threshold=args.score_threshold,
        task_tool_count=args.task_tool_count,
        log_dir=args.log_dir or None,
        console=console,
    )
    if args.output_dir and result.get("task_package"):
        task_dir = materialize_task_package(result["task_package"], seed, args.output_dir, adapter=adapter)
    else:
        task_dir = None
    print(json.dumps({
        "seed_id": result["seed_id"],
        "tool_candidates": len(result["tool_candidates"]),
        "tool_pool": len(result["tool_pool"]),
        "tool_chain": len(result["tool_chain"]),
        "task_package_errors": result["task_package_errors"],
        "task_package_warnings": result.get("task_package_warnings", []),
        "run_dir": result["run_dir"],
        "task_dir": str(task_dir) if task_dir else "",
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
