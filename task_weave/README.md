# File-Based Rollout

`synthesis` generates OSWorld-compatible tasks from seed files and
materializes them for rollout under `path_steer/rollout`. The repository contains source
code and portable examples only; seeds, VM images, generated tasks, results,
and credentials live outside this tree.

## Layout

```text
task_weave/
  synthesis/      Internal implementation package
    adapters/       Per-application seed preparation and validation
    explore/        Seed capture and exploration
    transform/      Tool extraction, enrichment, and chain selection
    synthesize/     Task package synthesis and materialization
    infra/          Managed VM and agent validation helpers
    runners/        Internal command implementations
    examples/       Portable task and tool-chain examples
    schemas/        Task, seed, and setup schemas
    tests/          Unit tests
  config.example.yaml
```

## Entry Points

Run commands from the `cua-universe` root:

```bash
./run rollout-synthesize --help
./run rollout-verify --help
./run rollout --help
```

- `rollout-synthesize`: create task packages from a seed manifest.
- `rollout-verify`: validate setup/materialized task packages.
- `rollout`: run an agent on materialized tasks and collect verifier scores.

## Configuration

`config.example.yaml` is a real Draw.io pipeline configuration and deliberately
contains no paths or credentials. Supply external artifacts through environment
variables instead of committing a machine-specific configuration:

```bash
export QCOW2_PATH=/path/to/Ubuntu.qcow2
export EXPLORE_MANIFEST=/path/to/drawio-explore-manifest.json
export SETUP_MANIFEST=/path/to/drawio-setup-manifest.json
export ROLLOUT_LOG_DIR=/path/to/logs
export ROLLOUT_OUTPUT_DIR=/path/to/task-packages
export KIMI_API_KEY=...  # or OPENAI_API_KEY

./run rollout-synthesize --config task_weave/config.example.yaml
```

The required external inputs are a seed manifest, base VM image, API
credentials, and output directories. The output and log directories must be
outside this repository.

## Dependencies

The rollout package builds on the local OSWorld environment. Install that
first, then install `task_weave/requirements.txt` in the same Python environment:

```bash
pip install -r osworld/requirements.txt
pip install -r task_weave/requirements.txt
```

Model-specific clients remain optional and should be installed only for the
agent selected in a rollout configuration.
