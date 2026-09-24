# Additional Data and Project Candidates

Read-only inventory under `${DATA_ROOT}`. Nothing in this list has been copied into the code release.

## CUA/OSWorld-related candidates outside the current CUA-Universe copy

| Path | Likely role | Action status |
|---|---|---|
| ${DATA_ROOT}/cua-universe | Earlier/split CUA-Universe pipeline checkout; inspect for code or manifests not present in OSWorld | Candidate for comparison; not copied or modified |
| ${DATA_ROOT}/OSWorld-main | Alternate OSWorld checkout; may contain benchmark patches and CLI runs | Candidate for diff/provenance review; untouched |
| ${DATA_ROOT}/OSWorld-MCP-main | OSWorld-MCP implementation/benchmark | External transfer benchmark; keep separate from core CUA-Universe |
| ${DATA_ROOT}/OSWorld-MCP-upstream | Upstream OSWorld-MCP reference | External reference; keep separate |
| ${DATA_ROOT}/gym | Experiment workspace with rollout assets, remote rollouts, and OSWorld data | High-priority data candidate; not copied |
| ${DATA_ROOT}/osworld_eval_results | OSWorld evaluation result bundles | Result candidate; not copied |
| ${DATA_ROOT}/results_qwen_gui_no_multi_apps | GUI evaluation results | Result candidate; not copied |
| ${DATA_ROOT}/remote_eval_downloads | Downloaded episode reports, step outputs, and comparison results | Result/trajectory candidate; not copied |
| ${DATA_ROOT}/api_logs | Agent/API rollout logs | Potential trajectory/evidence data; not copied |
| ${DATA_ROOT}/train_data | Training data candidate | Requires schema/license review before release |
| ${DATA_ROOT}/test_data | Test data candidate | Requires split/provenance review before release |
| ${DATA_ROOT}/osworld-qwen-remote-eval | Remote OSWorld evaluation workspace | Result/runner candidate; not copied |
| ${DATA_ROOT}/osworld_aliyun_cli | OSWorld CLI experiments | CLI evaluation candidate; not copied |
| ${DATA_ROOT}/osworld_efficiency_patch | Efficiency/trajectory patches | Path-Steer-related candidate; not copied |

## Top-level MCP projects or MCP-specific work (not part of CUA-Universe core)

| Path | Classification |
|---|---|
| ${DATA_ROOT}/MCP-Flow | MCP project; unrelated to core CUA-Universe release |
| ${DATA_ROOT}/MCP-Persona | MCP project/assets; separate release line |
| ${DATA_ROOT}/dolphin-mcp | MCP project; separate |
| ${DATA_ROOT}/dolphin-mcp_1 | MCP project copy/variant; separate |
| ${DATA_ROOT}/mcp-bench | MCP benchmark; external transfer/reference |
| ${DATA_ROOT}/mcp-bench_1 | MCP benchmark copy/variant; external transfer/reference |

## Other potentially useful artifacts

- ${DATA_ROOT}/aggregate_base_canonical.py and aggregate_ordered_mcp_runs.py: aggregation utilities.
- ${DATA_ROOT}/evaluation_protocol_paired_analysis.py and .md: evaluation analysis protocol.
- ${DATA_ROOT}/rejudge_indomain0715_missing_vlm_20260722.sh: VLM re-judging workflow.
- ${DATA_ROOT}/compute_mcp_tir.py and select_best_mcp_runs.py: MCP analysis utilities; keep outside core release.
- ${DATA_ROOT}/launch_*.sh, run_*.sh, retry_*.sh: experiment launch history; review before publishing.

## VLM score audit

- Scan scope: vlm_judge.json under ${DATA_ROOT}/gym/remote_rollouts, ${OSWORLD_ROOT}/results, ${DATA_ROOT}/osworld_eval_results, and ${DATA_ROOT}/remote_eval_downloads.
- Records with a numeric vlm_score: 4,450.
- Records with vlm_score < 0.75: 1,743 (39.17%).
- Observed score range: 0.10 to 0.98.
- Therefore the data does contain VLM scores below 0.75. They must be explicitly marked in any release manifest (for example, a quality field such as low_vlm_score=true), not silently filtered at this stage.
- Example low-score source: ${DATA_ROOT}/gym/remote_rollouts/.../vlm_judge.json (sample observed vlm_score=0.70, reason=parse error).

## Release recommendation

- Keep code in the CUA-Universe repository.
- Keep large seeds, screenshots, trajectories, and VLM judgments in a separate data release.
- Keep OSWorld-MCP and other MCP projects as external/reference datasets.
- Before publishing, deduplicate overlapping copies and attach provenance, license, split, application, modality, and VLM-score metadata.
