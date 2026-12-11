<div align="center">

<p align="center">
  <img src="assets/icon.png" width="156" alt="CUA-Universe Logo" />
</p>

# CUA-Universe

**A Scalable and Dynamic Environment for Hybrid GUI+CLI Agents**

<a href="https://arxiv.org/abs/2609.05374"><img src="https://img.shields.io/badge/arXiv-2609.05374-b31b1b?logo=arxiv&logoColor=white" alt="Paper"></a>
<a href="https://wwh0411.github.io/CUA-Universe/"><img src="https://img.shields.io/badge/Project-Homepage-0284c7?logo=googlechrome&logoColor=white" alt="Homepage"></a>
<a href="https://huggingface.co/datasets/tingtingg/CUA-Universe"><img src="https://img.shields.io/badge/HuggingFace-Dataset-f59e0b?logo=huggingface&logoColor=white" alt="Dataset"></a>
<a href="#-news"><img src="https://img.shields.io/badge/AAAI-2027-0b5cab" alt="AAAI 2027"></a>
<a href="#-16-desktop-applications"><img src="https://img.shields.io/badge/Applications-16-2563eb" alt="Applications"></a>
<a href="#-overview"><img src="https://img.shields.io/badge/Interface-GUI%20%2B%20CLI-0f766e" alt="Interface"></a>

<br>

[🌐 Homepage](https://wwh0411.github.io/CUA-Universe/) &nbsp;·&nbsp;
[📄 Paper](https://arxiv.org/abs/2609.05374) &nbsp;·&nbsp;
[🤗 Dataset](https://huggingface.co/datasets/tingtingg/CUA-Universe) &nbsp;·&nbsp;
[📈 Results](#-results) &nbsp;·&nbsp;
[🚀 Quickstart](#-quickstart) &nbsp;·&nbsp;
[📚 Citation](#-citation)

</div>

---

<p align="center">
  <a href="https://wwh0411.github.io/CUA-Universe/#film">
    <img src="docs/assets/cua-universe-preview.webp" width="100%" alt="CUA-Universe Showcase Film" />
  </a>
</p>

## 🗞️ News

- **[AAAI 2027]** 🎉 **CUA-Universe** has been accepted to **AAAI 2027**!
- **[2026-12]** 🚀 Released our open-source code, [project homepage](https://wwh0411.github.io/CUA-Universe/), showcase video, and [Hugging Face dataset](https://huggingface.co/datasets/tingtingg/CUA-Universe).
- **[2026-09-04]** 📄 Paper released on [arXiv](https://arxiv.org/abs/2609.05374).

---

## 🔍 Overview

<p align="center">
  <img src="assets/cua_universe_overview.png" width="100%" alt="CUA-Universe Overview (Figure 1)" />
</p>

**CUA-Universe** is a closed-loop environment-to-data pipeline that turns real desktop software into reproducible **hybrid GUI+CLI environments**, synthesizes controllable tasks over authentic seed files, and harvests verified trajectories for post-training.

| Stage | Core Loop | Role |
| :--- | :--- | :--- |
| **1. App-Forge** | `Installer Agent` → `Reproducible VM` → `Tool Construction` | Adapts 16 desktop apps into VMs with discovered, wrapped, or generated CLIs. |
| **2. Task-Weave** | `Operation Abstraction` → `Task Instantiation` → `Agentic Refinement` | Synthesizes grounded hybrid tasks of controllable difficulty from seed files. |
| **3. Path-Steer** | `Hybrid Interface` → `Path Steering Rollouts` → `Trajectory Harvesting` | Steers agents along efficient GUI+CLI paths and filters verified rollouts. |

---

## 📈 Results

Fine-tuning **Qwen3.5-9B** on CUA-Universe shifts behavior from inefficient GUI clicking and brittle CLI scripting toward effective GUI+CLI orchestration:

| Benchmark | Gain | Steps | Tokens |
| :--- | ---: | ---: | ---: |
| **CUA-Verse** *(160 held-out tasks)* | Score **+39.3 pts** *(18.9 → 58.2)* | **−37%** | **−60%** |
| **OSWorld** *(244 tasks, GUI → GUI+CLI)* | SR **+16.8 pts** *(23.4% → 40.2%)* | **−57%*** | **−44%*** |
| **OSWorld-MCP** *(244 tasks, 158 unseen tools)* | Score **+7.84 pts** *(21.67% → 29.51%)* | **−27%** | **−30%** |

<sub>\*OSWorld step and token reductions are computed on jointly solved tasks (2.35× fewer steps, 1.79× fewer tokens).</sub>

---

## 📦 16 Desktop Applications

| Domain | Applications |
| :--- | :--- |
| **Creative & Interactive** | Blender · Godot · draw.io · GIMP |
| **Office & Knowledge** | Zotero · LibreOffice Writer · LibreOffice Calc · LibreOffice Impress |
| **Media & Playback** | Kdenlive · OBS Studio · Audacity · VLC |
| **Technical & Web** | QGIS · VS Code · Thunderbird · Chrome |

---

## 🚀 Quickstart

```bash
git clone https://github.com/wwh0411/CUA-Universe.git
cd CUA-Universe

python3 -m pip install -r task_weave/requirements.txt
python3 -m pip install -r osworld/requirements.txt
python3 -m pip install -r benchmarks/osworld_mcp/requirements.txt

cp .env.example .env
./run help
```

<details>
<summary><b>CLI Commands &amp; Repository Layout</b></summary>

<br>

| Command | Purpose |
| :--- | :--- |
| `./run osworld-quickstart` | Run the OSWorld environment smoke test |
| `./run rollout-synthesize ...` | Synthesize seed-based hybrid tasks (`task_weave/`) |
| `./run rollout-verify ...` | Verify materialized task packages |
| `./run rollout ...` | Collect steered hybrid trajectories (`path_steer/`) |
| `./run osworld-eval ...` | Evaluate on OSWorld (`osworld/`) |
| `./run mcp-eval ...` | Evaluate zero-shot transfer on OSWorld-MCP (`benchmarks/osworld_mcp/`) |

```text
CUA-Universe/
├── app_forge/                 # 16 app CLI tools, JSON schemas & deploy/launch skills
├── task_weave/synthesis/      # seed-grounded hybrid task synthesis
├── path_steer/rollout/        # steered hybrid rollout & trajectory harvesting
├── osworld/                   # VM runtime & hybrid agent adapters
├── benchmarks/osworld_mcp/    # OSWorld-MCP zero-shot transfer evaluator
├── cache/                     # offline CLI installation bundles
└── run                        # unified CLI entry point
```

</details>

---

## 📚 Citation

```bibtex
@article{shi2026cuauniverse,
  title   = {CUA-Universe: A Scalable and Dynamic Environment for Hybrid GUI+CLI Agents},
  author  = {Shi, Haoting and Wang, Wenhao and Fang, Weicheng and Liang, Yaozhong and Jin, Tian and Zhao, Pengxiang and Liu, Guangyi and Chen, Siheng and Wang, Yanfeng},
  journal = {arXiv preprint arXiv:2609.05374},
  year    = {2026},
  url     = {https://arxiv.org/abs/2609.05374},
  note    = {Accepted to AAAI 2027}
}
```

## 🙏 Acknowledgements

Built upon [OSWorld](https://github.com/xlang-ai/OSWorld) and [OSWorld-MCP](https://github.com/X-PLUG/OSWorld-MCP).

<div align="center">
<br>
<sub>⭐ If you find CUA-Universe useful, please consider starring the repo and citing our paper.</sub>
</div>
