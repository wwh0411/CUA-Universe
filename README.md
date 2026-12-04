<div align="center">

<p align="center">
  <img src="assets/icon.png" width="180" alt="CUA-Universe Logo" />
</p>

# CUA-Universe

**A Scalable and Dynamic Environment for Hybrid GUI+CLI Agents**

<a href="https://arxiv.org/abs/2609.05374"><img src="https://img.shields.io/badge/arXiv-2609.05374-b31b1b?logo=arxiv&logoColor=white" alt="Paper"></a>
<a href="https://wwh0411.github.io/CUA-Universe/"><img src="https://img.shields.io/badge/Project-Homepage-0284c7?logo=googlechrome&logoColor=white" alt="Homepage"></a>
<a href="https://huggingface.co/datasets/tingtingg/CUA-Universe"><img src="https://img.shields.io/badge/HuggingFace-Dataset-f59e0b?logo=huggingface&logoColor=white" alt="Dataset"></a>
<a href="#-news"><img src="https://img.shields.io/badge/AAAI-2027-0b5cab" alt="AAAI 2027"></a>
<a href="#-application-coverage"><img src="https://img.shields.io/badge/Desktop%20Applications-16-2563eb" alt="Applications"></a>
<a href="#-closed-loop-environment-to-data-pipeline"><img src="https://img.shields.io/badge/Interface-GUI%20%2B%20CLI-0f766e" alt="Interface"></a>
<a href="#-empirical-gains-higher-success-rate-lower-cost"><img src="https://img.shields.io/badge/Success%20Rate-%2B39.3%20pts-16a34a" alt="Gains"></a>

<br>

[🌐 Homepage](https://wwh0411.github.io/CUA-Universe/) &nbsp;·&nbsp;
[📄 Paper](https://arxiv.org/abs/2609.05374) &nbsp;·&nbsp;
[🤗 Dataset](https://huggingface.co/datasets/tingtingg/CUA-Universe) &nbsp;·&nbsp;
[🎬 Demo Video](#-demo-video) &nbsp;·&nbsp;
[🚀 Setup](#-setup-and-usage) &nbsp;·&nbsp;
[📈 Results](#-empirical-gains-higher-success-rate-lower-cost) &nbsp;·&nbsp;
[📚 Citation](#-citation)

</div>

---

## 🎬 Demo Video

<p align="center">
  <a href="https://wwh0411.github.io/CUA-Universe/#film">
    <img src="docs/assets/cua-universe-preview.webp" width="100%" alt="CUA-Universe 44s Showcase Film: 1 -> 2 -> 4 -> 16 desktop apps (64 live episodes), pipeline & benchmark results" />
  </a>
</p>

<p align="center">
  <sub><b>44s Showcase Film</b> (inline animated preview — click to watch full 1080p HD with 120 BPM audio on the <a href="https://wwh0411.github.io/CUA-Universe/#film">Project Homepage</a>, or view the raw <a href="docs/assets/cua-universe-demo.mp4">1080p MP4</a>).</sub>
</p>

---

<p align="center">
  <img src="assets/cua_universe_overview.png" width="100%" alt="CUA-Universe overview: 16 desktop applications, the App-Forge, Task-Weave, and Path-Steer pipeline, and hybrid GUI+CLI agent gains." />
</p>

<p align="center">
  <sub><b>Figure 1.</b> CUA-Universe turns 16 real desktop applications into hybrid GUI+CLI environments, synthesizes controllable hybrid tasks, and harvests efficient trajectories for post-training.</sub>
</p>

> [!NOTE]
> **The problem.** Computer-use agents still act mostly through the GUI, producing inefficient trajectories. Real computer work is *hybrid* — visual-state inspection plus precise, high-throughput command-line operations over shared application state.
>
> **The bottleneck.** Scalable hybrid environments are scarce, because supporting both GUI and CLI over a real application usually means substantial manual engineering per application.

> [!TIP]
> **What you get.** One closed loop that takes you from a stock desktop application to verified hybrid trajectories — `App-Forge → Task-Weave → Path-Steer` — plus OSWorld and OSWorld-MCP evaluators to measure the result.

## 🗞️ News

- **[AAAI 2027]** 🎉 **CUA-Universe** has been accepted to **AAAI 2027**!
- **[2026-12]** 🎬 Released our [44s showcase video](#-demo-video), [project homepage](https://wwh0411.github.io/CUA-Universe/), and [Hugging Face dataset](https://huggingface.co/datasets/tingtingg/CUA-Universe).
- **[2026-09-04]** 📄 Paper released on [arXiv](https://arxiv.org/abs/2609.05374) and code open-sourced.

## 📑 Contents

| | |
| --- | --- |
| [🗞️ News](#-news) | [📦 Application Coverage](#-application-coverage) |
| [🔁 Closed-loop Environment-to-Data Pipeline](#-closed-loop-environment-to-data-pipeline) | [📁 Repository Structure](#-repository-structure) |
| [🔀 Interaction Behavior](#-interaction-behavior) | [🚀 Setup and Usage](#-setup-and-usage) |
| [📈 Empirical Gains](#-empirical-gains-higher-success-rate-lower-cost) | [📚 Citation](#-citation) |

---

## 🔁 Closed-loop Environment-to-Data Pipeline

```mermaid
flowchart LR
  subgraph AF["1 · App-Forge Environments"]
    direction LR
    A1[Installer Agent] --> A2[Reproducible VM<br/>+ Metadata] --> A3[Tool Construction]
  end

  subgraph TW["2 · Task-Weave Task Synthesis"]
    direction LR
    B1[Operation<br/>Abstraction] --> B2[Task<br/>Instantiation] --> B3[Agentic Task<br/>Refinement]
  end

  subgraph PS["3 · Path-Steer Hybrid Rollout"]
    direction LR
    C1[Hybrid<br/>Interface] --> C2[Path Steering<br/>Rollouts] --> C3[Traj<br/>Harvesting]
  end

  AF ==> TW ==> PS
```

### 🧩 1. App-Forge Environments

`Installer Agent` → `Reproducible VM + Metadata` → `Tool Construction`

Adapts applications into reproducible VMs and command-line surfaces it *discovers*, *wraps*, or *generates* — scaling to 16 applications.

### 🧵 2. Task-Weave Task Synthesis

`Operation Abstraction` → `Task Instantiation` → `Agentic Task Refinement`

Synthesizes diverse hybrid tasks of controllable difficulty from reusable operations over seed files.

### 🧭 3. Path-Steer Hybrid Rollout

`Hybrid Interface` → `Path Steering Rollouts` → `Traj Harvesting`

Steers rollouts along efficient hybrid paths and harvests verified trajectories for post-training.

---

## 🔀 Interaction Behavior

Training on this data shifts behavior from inefficient GUI interaction and brittle CLI scripting toward effective GUI+CLI orchestration.

| Interface | Behavior | |
| --- | --- | :---: |
| **GUI-Only** | Inefficient Interaction | 🖱️ |
| **CLI-Only** | Brittle Scripting | ⌨️ |
| **GUI+CLI Hybrid** | Efficient Orchestration | ✨ |

---

## 📈 Empirical Gains: Higher Success Rate, Lower Cost

Our 9B model improves both success and efficiency across all three evaluations.

| Evaluation | Result | Steps | Tokens |
| --- | ---: | ---: | ---: |
| **CUA-Verse** | SR **+39.3 pts** | 🟢 **−37%** | 🟢 **−60%** |
| **OSWorld** | SR **+16.8 pts** | 🟢 **−57%** | 🟢 **−44%** |
| **OSWorld-MCP** | Score **+7.84 pts** | 🟢 **−27%** | 🟢 **−30%** |

<sub>CUA-Verse and OSWorld-MCP are measured against a Qwen3.5-9B base; OSWorld is measured against the GUI-only variant of the same model.</sub>

---

## 📦 Application Coverage

CUA-Universe scales to **16** real desktop applications across four categories:

| Category | Applications |
| --- | --- |
| **Creative & Interactive** | Blender · Godot · Draw.io · GIMP |
| **Office & Knowledge** | Zotero · LibreOffice Writer · LibreOffice Calc · LibreOffice Impress |
| **Media & Playback** | Kdenlive · OBS Studio · Audacity · VLC |
| **Technical & Web** | QGIS · VS Code · Thunderbird · Chrome |

---

## 📁 Repository Structure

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

<details>
<summary><b>Where the skills live</b></summary>

<br>

The skills under `app_forge/skills/` cover CLI construction, application deployment, and VM launch:

| Skill | Purpose |
| --- | --- |
| `cli-doc-to-tools` | Turn application documentation into tool definitions |
| `gui-universe-deploy` | Deploy an application into a reproducible VM |
| `gui-universe-launch` | Launch an application inside the runtime |

Application-level `SKILL.md` files remain inside their CLI packages, because they are loaded by the corresponding harnesses.

</details>

---

## 🚀 Setup and Usage

Install the dependencies required by the component you want to run:

```bash
python3 -m pip install -r task_weave/requirements.txt
python3 -m pip install -r osworld/requirements.txt
python3 -m pip install -r benchmarks/osworld_mcp/requirements.txt

cp .env.example .env
./run help
```

<details open>
<summary><b>Command reference</b></summary>

<br>

| Command | Purpose |
| --- | --- |
| `./run osworld-quickstart` | Start the OSWorld environment smoke test |
| `./run rollout-synthesize ...` | Synthesize file-based hybrid tasks |
| `./run rollout-verify ...` | Verify materialized task packages |
| `./run rollout ...` | Run hybrid GUI+CLI trajectories |
| `./run osworld-eval ...` | Evaluate with OSWorld |
| `./run mcp-eval ...` | Evaluate transfer with OSWorld-MCP |

All command-specific arguments are passed through unchanged — run `./run <command> --help` for its options.

</details>

---

## 📚 Citation

**CUA-Universe: A Scalable and Dynamic Environment for Hybrid GUI+CLI Agents**<br>
Haoting Shi, Wenhao Wang, Weicheng Fang, Yaozhong Liang, Tian Jin, Pengxiang Zhao, Guangyi Liu, Siheng Chen, and Yanfeng Wang.<br>
*Accepted to AAAI 2027* · arXiv preprint [arXiv:2609.05374](https://arxiv.org/abs/2609.05374), September 4, 2026.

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

---

## 🙏 Acknowledgements

CUA-Universe builds on the [OSWorld](https://github.com/xlang-ai/OSWorld) desktop environment. The included `benchmarks/osworld_mcp/` directory provides the [OSWorld-MCP](https://github.com/X-PLUG/OSWorld-MCP) transfer-evaluation adapter used by the paper.

<div align="center">
<br>
<sub>⭐ If you find CUA-Universe useful, please consider citing the paper.</sub>
</div>
