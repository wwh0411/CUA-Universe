<div align="center">

# CUA-Universe

### A Scalable and Dynamic Environment for Hybrid GUI+CLI Agents

**Haoting Shi · Wenhao Wang · Weicheng Fang · Yaozhong Liang · Tian Jin · Pengxiang Zhao · Guangyi Liu · Siheng Chen · Yanfeng Wang**

[![Paper](https://img.shields.io/badge/arXiv-2609.05374-b31b1b?logo=arxiv)](https://arxiv.org/abs/2609.05374)
[![Applications](https://img.shields.io/badge/Desktop%20Applications-16-2563eb)](#application-coverage)
[![Interface](https://img.shields.io/badge/Interface-GUI%20%2B%20CLI-0f766e)](#overview)

[[Paper](https://arxiv.org/abs/2609.05374)]

</div>

<p align="center">
  <img src="assets/cua_universe_overview.png" width="100%" alt="CUA-Universe overview: 16 desktop applications, the App-Forge, Task-Weave, and Path-Steer pipeline, and hybrid GUI+CLI agent gains." />
</p>

## Overview

Computer-use agents still rely largely on graphical interfaces, which often leads to long and inefficient trajectories. Real computer workflows combine visual-state inspection with precise, high-throughput command-line operations, yet building environments that expose both interfaces over shared application state has traditionally required substantial application-specific engineering.

**CUA-Universe** is a scalable environment-to-data pipeline for turning real desktop software into hybrid GUI+CLI environments. It consists of three stages:

1. **App-Forge** adapts applications into reproducible virtual machines and creates command-line surfaces by discovering, wrapping, or generating tools.
2. **Task-Weave** composes diverse hybrid tasks with controllable difficulty from reusable operations over seed files.
3. **Path-Steer** guides agents along efficient hybrid interaction paths and harvests verified trajectories for post-training.

Training on the resulting trajectories shifts agent behavior away from inefficient GUI-only interaction and brittle CLI-only scripting toward coordinated GUI+CLI operation. The paper reports higher success with fewer interaction steps and tokens on CUA-Verse, OSWorld, and OSWorld-MCP.

| Evaluation | Improvement | Efficiency |
| --- | ---: | ---: |
| **CUA-Verse** | Score **+39.3 pts** | **-37%** steps, **-60%** tokens |
| **OSWorld** | Success rate **+16.8 pts** | **-57%** steps, **-44%** tokens |
| **OSWorld-MCP** | Score **+7.84 pts** | **-27%** steps, **-30%** tokens |

## Application coverage

CUA-Universe scales to 16 real desktop applications across four categories:

| Category | Applications |
| --- | --- |
| **Creative & Interactive** | Blender, Godot, Draw.io, GIMP |
| **Office & Knowledge** | Zotero, LibreOffice Writer, LibreOffice Calc, LibreOffice Impress |
| **Media & Playback** | Kdenlive, OBS Studio, Audacity, VLC |
| **Technical & Web** | QGIS, VS Code, Thunderbird, Chrome |

## Repository structure

```text
CUA-Universe/
├── app_forge/
│   ├── cli_tools/                 # application-specific CLI implementations
│   ├── tool_definitions/          # tool schemas and registries
│   └── skills/                    # CLI construction, deployment, and launch recipes
├── task_weave/synthesis/          # file-based hybrid task synthesis
├── path_steer/rollout/            # hybrid rollout and trajectory harvesting
├── osworld/                       # desktop runtime and selected agent adapters
├── benchmarks/osworld_mcp/        # OSWorld-MCP transfer evaluation
├── cache/                         # offline CLI installation bundles
└── run                            # unified entry point
```

The skills under `app_forge/skills/` cover CLI construction, application deployment, and VM launch. Application-level `SKILL.md` files remain inside their CLI packages because they are loaded by the corresponding harnesses.

## Setup and usage

Install the dependencies required by the component you want to run:

```bash
python3 -m pip install -r task_weave/requirements.txt
python3 -m pip install -r osworld/requirements.txt
python3 -m pip install -r benchmarks/osworld_mcp/requirements.txt

cp .env.example .env
./run help
```

| Command | Purpose |
| --- | --- |
| `./run rollout-synthesize ...` | Synthesize file-based hybrid tasks |
| `./run rollout-verify ...` | Verify materialized task packages |
| `./run rollout ...` | Run hybrid GUI+CLI trajectories |
| `./run osworld-eval ...` | Evaluate with OSWorld |
| `./run mcp-eval ...` | Evaluate transfer with OSWorld-MCP |

## Citation

**CUA-Universe: A Scalable and Dynamic Environment for Hybrid GUI+CLI Agents**<br>
Haoting Shi, Wenhao Wang, Weicheng Fang, Yaozhong Liang, Tian Jin, Pengxiang Zhao, Guangyi Liu, Siheng Chen, and Yanfeng Wang.<br>
arXiv preprint arXiv:2609.05374, September 4, 2026.

```bibtex
@article{shi2026cuauniverse,
  title   = {CUA-Universe: A Scalable and Dynamic Environment for Hybrid GUI+CLI Agents},
  author  = {Shi, Haoting and Wang, Wenhao and Fang, Weicheng and Liang, Yaozhong and Jin, Tian and Zhao, Pengxiang and Liu, Guangyi and Chen, Siheng and Wang, Yanfeng},
  journal = {arXiv preprint arXiv:2609.05374},
  year    = {2026}
}
```

## Acknowledgements

CUA-Universe builds on the OSWorld desktop environment. The included `benchmarks/osworld_mcp/` directory provides the OSWorld-MCP transfer-evaluation adapter used by the paper.
