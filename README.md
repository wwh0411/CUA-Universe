# CUA-Universe

### A scalable, dynamic environment for hybrid GUI + CLI computer-use agents

[![Paper](https://img.shields.io/badge/paper-arXiv%3A2609.05374-b31b1b?logo=arxiv)](https://arxiv.org/abs/2609.05374)
[![OSWorld--MCP](https://img.shields.io/badge/transfer%20evaluation-OSWorld--MCP-2563eb)](benchmarks/osworld_mcp/README.md)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776ab?logo=python&logoColor=white)](https://www.python.org/)
[![Reproducibility](https://img.shields.io/badge/reproducibility-file--based%20pipeline-0f766e)](#reproducibility)

CUA-Universe is the code release for **CUA-Universe: A Scalable and Dynamic Environment for Hybrid GUI+CLI Agents**. It turns application capabilities into reusable CLI tools, composes seed-conditioned tasks, and evaluates agents that combine visual interaction with structured tool calls.

> **Paper-aligned release.** The repository is intentionally organized around the three construction stages in the paper: **App-Forge → Task-Weave → Path-Steer**. Large VM images, model weights, private credentials, raw trajectories, and experiment dumps stay outside Git.

<p align="center">
  <strong>Discover applications</strong> &nbsp;→&nbsp;
  <strong>Weave hybrid tasks</strong> &nbsp;→&nbsp;
  <strong>Steer efficient rollouts</strong> &nbsp;→&nbsp;
  <strong>Evaluate transfer</strong>
</p>

## At a glance

| Stage | What it does | Code entry point | Main artifact |
| --- | --- | --- | --- |
| **App-Forge** | Installs applications, explores capabilities, and exposes stable CLI surfaces | `app_forge/` | CLI tools, schemas, and skills |
| **Task-Weave** | Selects seed files and composes multi-step GUI + CLI task packages | `task_weave/synthesis/` | File-based task packages |
| **Path-Steer** | Verifies tasks, runs model rollouts, and scores/harvests trajectories | `path_steer/rollout/` | Rollout trajectories and VLM scores |
| **OSWorld runtime** | Provides the VM, desktop environment, evaluator, and selected model adapters | `osworld/` | Reproducible execution substrate |
| **OSWorld-MCP** | Measures transfer to MCP tool invocation after rollout | `benchmarks/osworld_mcp/` | MCP transfer-evaluation results |

```mermaid
flowchart LR
    A[Seed manifests\nand app capabilities] --> B[App-Forge\nCLI surfaces + skills]
    B --> C[Task-Weave\nfile-based synthesis]
    C --> D[Materialized task\npackages]
    D --> E[Path-Steer\nverification + rollout]
    E --> F[GUI + CLI\ntrajectories]
    F --> G[VLM scoring\nand harvesting]
    G --> H[OSWorld-MCP\ntransfer evaluation]
```

## Repository map

```text
CUA-Universe/
├── app_forge/
│   ├── cli_tools/                 # application-specific CLI implementations
│   ├── tool_definitions/          # execute_cli schemas and registries
│   └── skills/                    # reproducible install/launch/tool-generation skills
├── task_weave/synthesis/          # file-based exploration, synthesis, validation
├── path_steer/rollout/            # rollout orchestration and trajectory handling
├── osworld/                       # VM/runtime, evaluator, and selected model adapters
├── benchmarks/osworld_mcp/        # related OSWorld-MCP transfer benchmark adapter
├── docs/data/                     # location-only data indexes and score audit notes
├── cache/                         # small offline CLI installation bundles
├── .env.example                   # credential/path template (safe placeholder values)
└── run                            # unified command entry point
```

`benchmarks/osworld_mcp/` is deliberately kept in the release: it is related to the paper's transfer evaluation, but it is **not** part of the Task-Weave synthesis pipeline. Historical generic synthesis code, one-off experiment scripts, monitors, VM images, and large generated data are not part of the public code surface.

## Skills: what is retained and why

The release does not contain disposable or duplicate top-level skills. Each retained skill is used by a different reproducibility boundary:

| Skill | Role |
| --- | --- |
| `app_forge/skills/cli-doc-to-tools/` | Converts CLI documentation into `app_forge/tool_definitions/` manifests |
| `app_forge/skills/gui-universe-deploy/` | Deploys applications and generates OSWorld task configuration |
| `app_forge/skills/gui-universe-launch/` | Starts and checks applications inside the OSWorld VM |
| `app_forge/cli_tools/*/skills/SKILL.md` | Package-embedded operation guides loaded by the corresponding CLI harness |

The seven package-embedded application skills (GIMP, Godot, Kdenlive, LibreOffice, OBS Studio, QGIS, and Zotero) are part of their CLI packages and must stay beside those packages. Removing them would make the harnesses incomplete, even though they are documentation files rather than Python modules.

## Quick start

```bash
git clone <your-github-url>/CUA-Universe.git
cd CUA-Universe

# Use the Python/OSWorld environment appropriate for your machine.
python3 -m pip install -r task_weave/requirements.txt
python3 -m pip install -r osworld/requirements.txt
python3 -m pip install -r benchmarks/osworld_mcp/requirements.txt

cp .env.example .env       # fill only local paths and API credentials
./run help
```

The VM image, Docker/OSWorld runtime, model endpoints, and application data are external prerequisites. The repository does not silently download or commit any of them.

## Commands

| Command | Purpose |
| --- | --- |
| `./run osworld-quickstart` | Run the OSWorld environment smoke test |
| `./run osworld-eval ...` | Run the standard OSWorld evaluator |
| `./run mcp-eval ...` | Run the OSWorld-MCP transfer evaluator |
| `./run rollout-synthesize ...` | Generate file-based task packages |
| `./run rollout-verify ...` | Verify materialized task packages |
| `./run rollout ...` | Run agent rollouts on verified packages |

Every command forwards its remaining arguments to the underlying runner. Use `--help` on the command you want to inspect.

## Reproducibility

The public repository is code-first. Data locations are documented without embedding machine-specific paths:

- [`docs/data/DATA_INDEX.md`](docs/data/DATA_INDEX.md) — expected seed, application, and output locations.
- [`docs/data/UNSCOPED_DATA_LIST.md`](docs/data/UNSCOPED_DATA_LIST.md) — candidate data inventory and VLM-score audit notes.
- [`app_forge/CLI_TOOLS.md`](app_forge/CLI_TOOLS.md) — CLI surface and installation-bundle inventory.

For a data release, retain records with `vlm_score >= 0.75` as the primary public set. Lower-scoring records should remain traceable in an audit manifest rather than being silently deleted. Replace the placeholders in the data indexes with your local `$DATA_ROOT`, `$OSWORLD_ROOT`, and `$CUA_ROOT` when reproducing experiments.

## Validation before publishing

The lightweight checks that work without a VM or model endpoint are:

```bash
./run help
python3 -m pytest task_weave/synthesis/tests
python3 -m json.tool app_forge/tool_definitions/cli-anything-gimp.json
```

Full VM startup, model rollout, and MCP evaluation additionally require `/dev/kvm` or the configured virtualization backend, an OSWorld VM image, installed application bundles, and valid endpoint credentials. Those external requirements are intentionally represented by `.env.example` rather than checked into the repository.

## Related resources

- [CUA-Universe paper (arXiv:2609.05374)](https://arxiv.org/abs/2609.05374)
- [OSWorld-MCP adapter included in this release](benchmarks/osworld_mcp/README.md)
- [OSWorld](https://github.com/xlang-ai/OSWorld)

## Citation

If you use this code or the generated task environment, please cite the [CUA-Universe paper](https://arxiv.org/abs/2609.05374). The OSWorld-MCP adapter has its own citation information in [`benchmarks/osworld_mcp/README.md`](benchmarks/osworld_mcp/README.md).

## License

Check the license files shipped with the corresponding upstream components before redistribution. Before creating the public GitHub repository, add the project-level license selected by the authors and preserve upstream notices in vendored components.
