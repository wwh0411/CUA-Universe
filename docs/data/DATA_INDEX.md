# CUA-Universe Data Index

This index is location-only. Set `OSWORLD_ROOT` to the local OSWorld checkout,
`CUA_ROOT` to this repository, and `DATA_ROOT` to the directory containing
experiment workspaces. Data remains outside this repository.

Source: ${OSWORLD_ROOT}

## Application inventory

| App | Seed/data location | CLI/tool definitions | Synthesis/config hints |
|---|---|---|---|
| Audacity | ${OSWORLD_ROOT}/cache/audacity_seeds (43 files, 11M) | ${OSWORLD_ROOT}/tool_definitions/cli-anything-audacity-live.json<${OSWORLD_ROOT}/tool_definitions/cli-anything-audacity.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_audacity.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_audacity_18perseed_150chain_gpt54.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_audacity_rollout.yaml< |
| Blender | No dedicated seed directory found; task/seed references at ${OSWORLD_ROOT}/evaluation_examples/generated_tasks/blender.json and CLI example at ${OSWORLD_ROOT}/evaluation_examples/examples/CLI-test | ${OSWORLD_ROOT}/tool_definitions/Command Line Arguments - Blender 5.1 Manual.html<${OSWORLD_ROOT}/tool_definitions/blender-bpy-reference.md<${OSWORLD_ROOT}/tool_definitions/cli-anything-blender.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_blender_210tasks_v5.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_blender_60tasks_v4.yaml< |
| Browser/Chrome | ${OSWORLD_ROOT}/cache/browser_seeds (13 files, 15K) | ${OSWORLD_ROOT}/tool_definitions/cli-anything-browser.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_browser.yaml< |
| draw.io | ${OSWORLD_ROOT}/cache/drawio_seeds (61 files, 2.1M) | ${OSWORLD_ROOT}/tool_definitions/cli-anything-drawio.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_drawio.yaml< |
| GIMP | ${OSWORLD_ROOT}/cache/gimp_seeds (85 files, 3.5M) | ${OSWORLD_ROOT}/tool_definitions/cli-anything-gimp.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_gimp.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_gimp_40seed_10task_150chain.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_gimp_40seed_15task_180chain_seedquality.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_gimp_seed_rebuild_smoke.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_gimp_smoke.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_gimp_smoke_resynth.yaml< |
| Godot | ${OSWORLD_ROOT}/cache/godot_seeds (21 files, 35K) | ${OSWORLD_ROOT}/tool_definitions/godot-cli.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_godot_overlay.yaml< |
| Kdenlive |  ${OSWORLD_ROOT}/cache/kdenlive_web_seeds_30 (30 web-video seeds) | ${OSWORLD_ROOT}/tool_definitions/cli-anything-kdenlive.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_kdenlive.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_kdenlive_full300_gui15.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_kdenlive_full300_rollout.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_kdenlive_gui15.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_kdenlive_smoke2.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_kdenlive_smoke2_resynth.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_kdenlive_smoke2_resynth_10.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_kdenlive_smoke2_rollout.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_kdenlive_smoke2_rollout_10.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_kdenlive_smoke2_rollout_10_fix60p6.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_kdenlive_smoke2_seq.yaml< |
| LibreOffice Calc | ${OSWORLD_ROOT}/cache/libreoffice_calc_seeds (68 files, 338K) | ${OSWORLD_ROOT}/tool_definitions/cli-anything-libreoffice_calc.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_libreoffice_calc.yaml< |
| LibreOffice Impress | ${OSWORLD_ROOT}/cache/libreoffice_impress_seeds (20 files, 7.5M) | ${OSWORLD_ROOT}/tool_definitions/cli-anything-libreoffice_impress.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_libreoffice_impress.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_libreoffice_impress_remote.yaml< |
| LibreOffice Writer | ${OSWORLD_ROOT}/cache/libreoffice_writer_seeds (17 files, 136K) | (none by filename; inspect tool_definitions/) | ${OSWORLD_ROOT}/synthesis_file_based/config_libreoffice_writer.yaml< |
| OBS Studio | ${OSWORLD_ROOT}/cache/obs_studio_seeds (61 files, 448K) | ${OSWORLD_ROOT}/tool_definitions/cli-anything-obs-studio.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_obs_studio.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_obs_studio_smoke.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_obs_studio_smoke_rollout.yaml< |
| QGIS | ${OSWORLD_ROOT}/cache/qgis_seeds (21 files, 75K) | ${OSWORLD_ROOT}/tool_definitions/qgis-cli.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_qgis_overlay.yaml< |
| Thunderbird | ${OSWORLD_ROOT}/cache/thunderbird_seeds (6 files, 4.0K) | ${OSWORLD_ROOT}/tool_definitions/thunderbird-cli.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_thunderbird_20seed_300_remote.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_thunderbird_20seed_400_fixed_remote.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_thunderbird_20seed_400_remote.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_thunderbird_20seed_quality_remote.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_thunderbird_2seed_30.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_thunderbird_2seed_30_remote.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_thunderbird_quick.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_thunderbird_smoke.yaml<${OSWORLD_ROOT}/synthesis_file_based/generate_thunderbird_local_stable_20.py< |
| VLC | ${OSWORLD_ROOT}/cache/vlc_seeds (39 files, 20M) | ${OSWORLD_ROOT}/tool_definitions/vlc-cli.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_vlc.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_vlc_explore_40.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_vlc_full_15tasks_180chains.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_vlc_smoke.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_vlc_smoke_15tasks.yaml< |
| VS Code | ${OSWORLD_ROOT}/cache/vscode_seeds (15 files, 12K) | ${OSWORLD_ROOT}/tool_definitions/vscode-cli.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_vs_code_30.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_vs_code_30_hard.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_vs_code_hard_seed10.yaml<${OSWORLD_ROOT}/synthesis_file_based/config_vs_code_simple_seed10.yaml< |
| Zotero | ${OSWORLD_ROOT}/cache/zotero_seeds (221 files, 642M) | ${OSWORLD_ROOT}/tool_definitions/cli-anything-zotero.json< | ${OSWORLD_ROOT}/synthesis_file_based/config_zotero.yaml< |

## Shared benchmark and rollout locations

- Tasks/examples: ${OSWORLD_ROOT}/evaluation_examples
- Generated tasks: ${OSWORLD_ROOT}/evaluation_examples/generated_tasks
- Rollout traces: ${OSWORLD_ROOT}/traces
- Trajectories: ${OSWORLD_ROOT}/trajectories
- Results and summaries: ${OSWORLD_ROOT}/results
- Application assets: ${OSWORLD_ROOT}/assets
- CLI archives: ${OSWORLD_ROOT}/cache/cli-anything-*.tar.gz and ${OSWORLD_ROOT}/cache/cli_extract_tmp

## CUA-Universe pipeline mapping

- App-Forge: `${CUA_ROOT}/app_forge/cli_tools/`, `${CUA_ROOT}/app_forge/tool_definitions/`, and `${CUA_ROOT}/app_forge/skills/`
- Task-Weave: `${CUA_ROOT}/task_weave/synthesis/` and `${CUA_ROOT}/task_weave/config.example.yaml`, plus the seed locations above
- Path-Steer: `${CUA_ROOT}/path_steer/rollout/`, with results and trajectories kept outside the repository
- OSWorld-MCP transfer evaluation: `${CUA_ROOT}/benchmarks/osworld_mcp/`; this is a paper evaluation target, not a Task-Weave synthesis stage

## Additional data candidates and VLM quality audit

- Full candidate list: `docs/data/UNSCOPED_DATA_LIST.md`
- Candidate data remains under `${DATA_ROOT}` and was not copied into this code release.
- VLM audit scope: gym/remote_rollouts, OSWorld/results, osworld_eval_results, and remote_eval_downloads.
- Numeric vlm_score records: 4,450.
- Records with vlm_score < 0.75: 1,743 (39.17%).
- Observed score range: 0.10-0.98.
- Release implication: retain the low-score records but mark them in metadata; do not silently filter them yet.
