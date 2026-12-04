/* ==========================================================================
   CUA-Universe · Interactive Universe Engine, Simulator, Registry & Charts
   ========================================================================== */

(() => {
  'use strict';

  /* ------------------------------------------------------------------------
     1. BILINGUAL DICTIONARY (EN / 中文)
     ------------------------------------------------------------------------ */
  const I18N = {
    en: {
      'nav.film': 'Video',
      'nav.simulator': 'Live Demo',
      'nav.pipeline': 'Pipeline',
      'nav.apps': '16 Apps · 404 Tools',
      'nav.benchmarks': 'Benchmarks',
      'nav.seeds': 'Seeds & Figures',
      'nav.quickstart': 'Quickstart',
      'hero.badge': 'Closed-Loop Hybrid Environment-to-Data Pipeline',
      'hero.subtitle': 'A Scalable and Dynamic Environment for Hybrid GUI+CLI Agents',
      'hero.lead': 'Real computer work combines <strong>visual inspection</strong> with <strong>high-throughput command-line execution</strong> over shared state. CUA-Universe adapts <strong>16 real desktop applications</strong> into reproducible hybrid environments (<em>App-Forge</em>), synthesizes grounded compositional tasks (<em>Task-Weave</em>), and harvests verified hybrid trajectories (<em>Path-Steer</em>).',
      'cta.paper': 'arXiv Paper (2609.05374)',
      'cta.code': 'GitHub Code',
      'cta.dataset': 'Hugging Face Dataset',
      'cta.film': '▶ Watch Video',
      'film.kicker': 'OFFICIAL SHOWCASE FILM · 16 APPS · 64 LIVE EPISODES',
      'film.title': 'Watch CUA-Universe Across 16 Real Desktop Apps',
      'film.desc': 'From a single hybrid GUI+CLI workflow to 4 concurrent desktop tasks and a panoramic 16-app / 64-episode matrix—each stream powered by real recorded actions and live CLI execution, followed by our closed-loop pipeline and benchmark impact.',
      'traj.kicker': 'REAL RECORDED TRAJECTORIES · UBUNTU DESKTOP',
      'traj.title': 'Four Featured Hybrid GUI+CLI Episodes',
      'traj.desc': 'Inspect the four opening trajectories individually—combining live Ubuntu GUI actions with structured CLI execution and verifiable file outputs.',
      'metric.apps': 'Real Desktop Apps',
      'metric.cmds': 'Agent-Visible CLI Tools',
      'metric.episodes': 'Verified Hybrid Episodes',
      'metric.cuaverse': 'CUA-Verse Score Gain',
      'metric.osworld': 'OSWorld Hybrid Gain',
      'paradigm.kicker': 'WHY HYBRID GUI+CLI ORCHESTRATION?',
      'paradigm.title': 'Breaking the Single-Modality Bottleneck',
      'paradigm.desc': 'GUI-only agents suffer from tedious element-by-element clicking, while CLI-only scripts go blind on visual layout and live UI state. CUA-Universe trains agents to switch modalities dynamically over the same persistent artifact.',
      'paradigm.guiDesc': 'Strong visual perception, but brittle and slow on batch edits, deep nested settings, and exact numerical parameters—often exhausting the 60-step budget.',
      'paradigm.cliDesc': 'Fast and exact for structured operations, yet lacks visual perception for spatial layout, 3D camera framing, poster composition, or live GUI state inspection.',
      'paradigm.hybridDesc': 'Inspects visual context via GUI, drops to structured application CLIs for precise/batch mutations, and verifies persistence across shared application state.',
      'sim.kicker': 'INTERACTIVE TRAJECTORY REPLAY',
      'sim.title': 'Watch GUI+CLI Orchestration in Action',
      'sim.desc': 'Select a real desktop scenario from the paper to compare how a <strong>GUI-Only baseline</strong> stalls in UI menus while our <strong>CUA-Universe Hybrid Agent</strong> coordinates visual grounding with structured CLI execution.',
      'pipe.kicker': 'ARCHITECTURE · CLOSED-LOOP ENVIRONMENT-TO-DATA',
      'pipe.title': 'App-Forge → Task-Weave → Path-Steer',
      'pipe.desc': 'Driven by coding and multimodal agents rather than manual per-app engineering, CUA-Universe converts stock desktop applications into continuous generators of verified hybrid tasks and training trajectories on a single commodity CPU server.',
      'apps.kicker': 'ECOSYSTEM · 16 REAL DESKTOP APPLICATIONS',
      'apps.title': 'Interactive 16-App & 404-Command Registry Explorer',
      'apps.desc': 'Click any desktop application below to inspect its seed format, CLI backend architecture, real subcommand families from Appendix C, and live JSON invocation syntax.',
      'bench.kicker': 'EMPIRICAL EVALUATION · ACCURACY MEETS EFFICIENCY',
      'bench.title': '3× Higher Success at a Fraction of the Cost',
      'bench.desc': 'Fine-tuning Qwen3.5-9B with LoRA on 4,923 CUA-Universe trajectories lifts an open 9B model past proprietary Kimi K2.5 on CUA-Verse, unlocks +41 newly solved tasks on OSWorld, and transfers zero-shot to unseen OSWorld-MCP tools.',
      'seeds.kicker': 'GROUNDED IN REAL ARTIFACTS · APPENDIX D & E',
      'seeds.title': 'Authentic Application Seeds & Steered Trajectories',
      'seeds.desc': 'Every Task-Weave instruction is conditioned on a real, pre-loaded project file harvested and normalized by a coding agent—eliminating hallucinated UI targets and enabling deterministic verification.',
      'qs.kicker': 'OPEN-SOURCE RELEASE · UNIFIED CLI ENTRYPOINT',
      'qs.title': 'Run CUA-Universe in Minutes',
      'qs.desc': 'The entire data-generation recipe runs on CPU-only VMs (32 concurrent environments on one 128-core server in ~1.3 days) with a unified <code>./run</code> workflow across synthesis, rollout, and evaluation.'
    },
    zh: {
      'nav.film': '宣传视频',
      'nav.simulator': '实时编排演示',
      'nav.pipeline': '闭环管线',
      'nav.apps': '16 应用 · 404 工具',
      'nav.benchmarks': '实验评测',
      'nav.seeds': '真实种子与轨迹',
      'nav.quickstart': '快速上手',
      'hero.badge': '全自动环境到数据闭环 · GUI+CLI 协同智能体框架',
      'hero.subtitle': '面向 GUI+CLI 混合计算机使用智能体的可扩展动态环境',
      'hero.lead': '真实的计算机操作天然融合<strong>视觉界面感知（GUI）</strong>与<strong>高吞吐精准命令行执行（CLI）</strong>。CUA-Universe 将 <strong>16 款真实桌面软件</strong>自动化适配为共享状态的混合环境（<em>App-Forge</em>），基于真实工程种子合成难度可控的混合任务（<em>Task-Weave</em>），并通过高效路径引导采集高质量后训练轨迹（<em>Path-Steer</em>）。',
      'cta.paper': 'arXiv 论文 (2609.05374)',
      'cta.code': 'GitHub 代码仓库',
      'cta.dataset': 'Hugging Face 数据集',
      'cta.film': '▶ 观看演示视频',
      'film.kicker': '官方演示影片 · 16 款桌面软件 · 64 路实时混合轨迹',
      'film.title': '直击 CUA-Universe 16 款真实桌面软件协同运行',
      'film.desc': '从单任务 GUI+CLI 混合操作起步，逐步展开至四屏同播与 16 App / 64 Episode 渐进加速全景，每一路画面同步展示真实操作与 CLI 命令行，完整呈现闭环管线与跨基准成绩。',
      'traj.kicker': '真实桌面录制轨迹 · UBUNTU 环境',
      'traj.title': '四条精选 GUI+CLI 混合轨迹逐条播放',
      'traj.desc': '独立查看片头四款真实桌面软件（Blender、Kdenlive、VLC、GIMP）的完整录制过程，直观感受 GUI 视觉感知与 CLI 精准执行的协同。',
      'metric.apps': '真实桌面软件环境',
      'metric.cmds': '智能体可用 CLI 工具',
      'metric.episodes': '高置信验证混合轨迹',
      'metric.cuaverse': 'CUA-Verse 得分提升',
      'metric.osworld': 'OSWorld 混合模式增益',
      'paradigm.kicker': '为什么需要 GUI+CLI 跨模态协同？',
      'paradigm.title': '突破单一交互模态的效率与感知瓶颈',
      'paradigm.desc': '纯 GUI 智能体在批处理与深层配置中冗长脆弱，纯 CLI 脚本则无法感知视觉布局与界面实时状态。CUA-Universe 让智能体在同一持久化项目状态上动态切换最优模态。',
      'paradigm.guiDesc': '具备直观视觉定位能力，但在批量编辑、多层嵌套菜单与精确数值设定中步数冗长，极易耗尽 60 步预算。',
      'paradigm.cliDesc': '结构化修改迅速精准，但缺乏对画布排版、3D 镜头视角、海报图层位置及实时界面状态的视觉感知。',
      'paradigm.hybridDesc': '通过 GUI 观察布局与定位目标，切入应用专属 CLI 完成高吞吐精准写入，并在共享文件状态上闭环验证。',
      'sim.kicker': '交互式双模态轨迹重放',
      'sim.title': '直击 GUI+CLI 混合编排现场',
      'sim.desc': '切换论文中的真实桌面任务场景，实时对比<strong>纯 GUI 基线</strong>如何在深层界面中受阻，而 <strong>CUA-Universe 9B 混合模型</strong>如何协同视觉定位与 CLI 工具一步到位。',
      'pipe.kicker': '核心方法 · 环境到数据的闭环管线',
      'pipe.title': 'App-Forge → Task-Weave → Path-Steer',
      'pipe.desc': '无需逐应用手工工程，由编码智能体与多模态模型全自动驱动，仅凭单台 128 核普通 CPU 服务器即可在约 1.3 天内完成全量环境运行与高质量轨迹合成。',
      'apps.kicker': '全景生态 · 16 款真实桌面软件',
      'apps.title': '16 款应用与 404 个 CLI 工具交互探索器',
      'apps.desc': '点击任意桌面应用，实时查看其真实项目种子格式、CLI 适配机制、论文附录 C 完整命令族以及 JSON 工具调用示例。',
      'bench.kicker': '实验结果 · 成功率与执行效率双跃升',
      'bench.title': '3 倍成功率提升，60% Token 成本下降',
      'bench.desc': '基于 4,923 条验证轨迹对 Qwen3.5-9B 进行 LoRA 微调，在 CUA-Verse 上超越闭源教师模型 Kimi K2.5，在 OSWorld 上新解锁 +41 个困难任务，并零样本迁移至未见过的 OSWorld-MCP 工具接口。',
      'seeds.kicker': '锚定真实工程文件 · 论文附录 D & E',
      'seeds.title': '真实桌面种子文件与引导轨迹剖析',
      'seeds.desc': '所有 Task-Weave 任务均构建于编码智能体采集并标准化的真实工程文件之上，彻底消除虚构元素幻觉，保障任务可执行、可验证。',
      'qs.kicker': '开源发布 · 统一命令行入口',
      'qs.title': '几分钟内启动 CUA-Universe',
      'qs.desc': '完整环境支持纯 CPU 虚拟机高并发运行（单机 32 并发），通过统一的 <code>./run</code> 脚本串联任务合成、混合采样与跨基准评测。'
    }
  };

  let currentLang = 'en';

  /* ------------------------------------------------------------------------
     2. 3D INTERACTIVE DUAL-MODALITY UNIVERSE CANVAS (HERO BACKGROUND)
     ------------------------------------------------------------------------ */
  function initUniverseCanvas() {
    const canvas = document.getElementById('universeCanvas');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    let width = 0;
    let height = 0;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);
    let pointerX = 0;
    let pointerY = 0;

    const APP_LABELS = [
      'Blender', 'Draw.io', 'Zotero', 'Godot', 'QGIS', 'Kdenlive', 'OBS', 'Audacity',
      'GIMP', 'VS Code', 'VLC', 'Chrome', 'Writer', 'Calc', 'Impress', 'Thunderbird'
    ];

    const nodes = [];
    const NODE_COUNT = 68;

    function resize() {
      const rect = canvas.parentElement.getBoundingClientRect();
      width = rect.width;
      height = rect.height;
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    for (let i = 0; i < NODE_COUNT; i++) {
      const isAppNode = i < APP_LABELS.length;
      const modality = i % 2 === 0 ? 'gui' : 'cli';
      nodes.push({
        x: Math.random() * 1400,
        y: Math.random() * 760,
        vx: (Math.random() - 0.5) * 0.38,
        vy: (Math.random() - 0.5) * 0.38,
        r: isAppNode ? 3.2 : 1.7 + Math.random() * 1.4,
        label: isAppNode ? APP_LABELS[i] : null,
        modality,
        phase: Math.random() * Math.PI * 2
      });
    }

    window.addEventListener('resize', resize);
    resize();

    window.addEventListener('pointermove', (e) => {
      const rect = canvas.getBoundingClientRect();
      pointerX = e.clientX - rect.left;
      pointerY = e.clientY - rect.top;
    });

    let tick = 0;
    function render() {
      tick += 0.014;
      ctx.clearRect(0, 0, width, height);

      for (let i = 0; i < nodes.length; i++) {
        const n = nodes[i];
        n.x += n.vx;
        n.y += n.vy;

        if (n.x < 0) n.x = width;
        if (n.x > width) n.x = 0;
        if (n.y < 0) n.y = height;
        if (n.y > height) n.y = 0;

        // Gentle pointer attraction
        if (pointerX > 0 && pointerY > 0 && pointerY < height) {
          const dx = pointerX - n.x;
          const dy = pointerY - n.y;
          const dist = Math.hypot(dx, dy);
          if (dist < 190 && dist > 8) {
            n.x += (dx / dist) * 0.28;
            n.y += (dy / dist) * 0.28;
          }
        }
      }

      // Synaptic links between nearby GUI & CLI nodes
      for (let i = 0; i < nodes.length; i++) {
        for (let j = i + 1; j < nodes.length; j++) {
          const a = nodes[i];
          const b = nodes[j];
          const dx = a.x - b.x;
          const dy = a.y - b.y;
          const d2 = dx * dx + dy * dy;
          if (d2 < 17500) {
            const alpha = (1 - d2 / 17500) * 0.22;
            ctx.strokeStyle = a.modality !== b.modality
              ? `rgba(52, 211, 153, ${alpha})`
              : `rgba(56, 189, 248, ${alpha * 0.85})`;
            ctx.lineWidth = 0.85;
            ctx.beginPath();
            ctx.moveTo(a.x, a.y);
            ctx.lineTo(b.x, b.y);
            ctx.stroke();
          }
        }
      }

      // Draw nodes and app labels
      ctx.font = '600 10.5px "JetBrains Mono", monospace';
      for (const n of nodes) {
        const pulse = 1 + Math.sin(tick + n.phase) * 0.22;
        const color = n.modality === 'gui' ? '56, 189, 248' : '52, 211, 153';
        ctx.fillStyle = `rgba(${color}, 0.85)`;
        ctx.beginPath();
        ctx.arc(n.x, n.y, n.r * pulse, 0, Math.PI * 2);
        ctx.fill();

        if (n.label) {
          ctx.fillStyle = 'rgba(203, 213, 225, 0.42)';
          ctx.fillText(n.label, n.x + 7, n.y + 3.5);
        }
      }

      requestAnimationFrame(render);
    }

    requestAnimationFrame(render);
  }

  /* ------------------------------------------------------------------------
     3. LIVE DUAL-MODALITY ORCHESTRATION SIMULATOR DATA & ENGINE
     ------------------------------------------------------------------------ */
  const SCENARIOS = {
    vscode: {
      prompt: 'Modify VS Code configuration so the cursor stays focused in the Debug Console on breakpoint hits instead of snapping back to the editor, and verify persistence.',
      seed: 'Seed: Workspace + ~/.config/Code/User/settings.json',
      winTitle: 'VS Code — Settings UI',
      toolName: 'vscode-cli + jq/json',
      sidebar: ['Commonly Used', 'Text Editor', 'Workbench', 'Features → Debug', 'Extensions'],
      activeSide: 3,
      frames: [
        {
          cursor: [28, 52],
          guiSearch: 'debug focus console...',
          guiRows: ['Debug: Inline Values [off]', 'Debug: Open Debug [openOnDebugBreak]'],
          guiStep: '4 / 60', guiTok: '38K', guiStatus: 'Searching UI',
          guiLog: ['GUI', 'pyautogui.click(182, 94) → typewrite("debug focus")'],
          hybStep: '2', hybTok: '14K', hybStatus: 'GUI Inspect',
          hybVis: '👁️ Located Debug Settings category & verified active user profile path',
          hybTerm: '$ code --reuse-window "$HOME/.config/Code/User/settings.json"\n{"rc": 0, "status": "opened_in_active_window"}',
          hybLog: ['GUI', 'Inspect Debug settings UI to identify target key debug.focusEditorOnBreak']
        },
        {
          cursor: [64, 68],
          guiSearch: 'focusEditor',
          guiRows: ['Debug: Focus Window On Break [✓]', 'Debug: Focus Editor On Break [✓]'],
          guiStep: '19 / 60', guiTok: '134K', guiStatus: 'Scrolling',
          guiLog: ['GUI', 'pyautogui.scroll(-5) → misclicks adjacent checkbox row'],
          hybStep: '7', hybTok: '49K', hybStatus: 'CLI Mutate',
          hybVis: '🔄 Shared settings.json updated on disk · GUI editor auto-reloaded',
          hybTerm: '$ python3 -c \'import json,os; p=os.path.expanduser("~/.config/Code/User/settings.json"); d=json.load(open(p)); d["debug.focusEditorOnBreak"]=False; json.dump(d,open(p,"w"),indent=2)\'\n{"rc": 0, "debug.focusEditorOnBreak": false}',
          hybLog: ['CLI', 'Write "debug.focusEditorOnBreak": false atomically to settings.json']
        },
        {
          cursor: [54, 78],
          guiSearch: 'focus break editor',
          guiRows: ['Checkbox toggled twice (reverted)', 'Unsaved Workspace override conflict'],
          guiStep: '43 / 60', guiTok: '248K', guiStatus: 'Looping',
          guiLog: ['WARN', 'Repeated search & click fails to commit persistent User setting'],
          hybStep: '12', hybTok: '86K', hybStatus: 'CLI Verify',
          hybVis: '✅ Checkbox "Debug: Focus Editor On Break" confirmed unchecked in live UI',
          hybTerm: '$ code --status && grep -n "focusEditorOnBreak" ~/.config/Code/User/settings.json\n14:  "debug.focusEditorOnBreak": false',
          hybLog: ['CLI', 'Verify persistence on disk (rc=0) before visual confirmation']
        },
        {
          cursor: [72, 40],
          guiSearch: 'exhausted 60-step budget',
          guiRows: ['debug.focusEditorOnBreak still true', 'Trajectory terminated: Reward = 0'],
          guiStep: '60 / 60', guiTok: '326K', guiStatus: 'Reward: 0 ✕',
          guiFail: true,
          guiLog: ['WARN', 'Budget exhausted at 60 steps without valid configuration commit (Reward 0)'],
          hybStep: '17', hybTok: '118K', hybStatus: 'Reward: 1.0 ✓',
          hybDone: true,
          hybVis: '🏆 Completed in 5 CLI calls + 12 GUI actions · Persistent state verified!',
          hybTerm: '{"action": "computer.terminate", "parameters": {"status": "success"}}\n# VLM / Official Verifier Score: 1.0 (Saved 72% steps)',
          hybLog: ['GUI', 'computer.terminate(status="success") → Verified Reward 1.0']
        }
      ]
    },
    drawio: {
      prompt: 'Add a crimson "Cache Layer" cylinder node between API Gateway and Database on Page 1, wire orthogonal labeled connectors, and export an updated PNG diagram.',
      seed: 'Seed: 06_drawio_coffee_flowchart.drawio',
      winTitle: 'draw.io — Flowchart Canvas',
      toolName: 'cli-anything-drawio --json',
      sidebar: ['General Shapes', 'Misc / Cloud', 'Arrows', 'Style Panel', 'Arrange'],
      activeSide: 0,
      frames: [
        {
          cursor: [22, 48],
          guiSearch: 'Dragging cylinder icon...',
          guiRows: ['Canvas zoom 75% · node overlap', 'Connector anchor missed by 6px'],
          guiStep: '14 / 60', guiTok: '112K', guiStatus: 'Dragging UI',
          guiLog: ['GUI', 'pyautogui.dragTo(485, 310) → cylinder misaligned over existing edge'],
          hybStep: '3', hybTok: '22K', hybStatus: 'GUI + CLI Read',
          hybVis: '👁️ Inspected diagram layout & node coordinates via GUI + shape list',
          hybTerm: '$ cli-anything-drawio --json --project flow.drawio shape list\n[{"id":"n2","value":"API Gateway","x":220,"y":180},{"id":"n5","value":"Database","x":540,"y":180}]',
          hybLog: ['CLI', 'drawio_shape_list retrieves exact node IDs (n2, n5) & coordinates']
        },
        {
          cursor: [68, 62],
          guiSearch: 'Hex color picker #FF0000',
          guiRows: ['Line routing tangled', 'Label text clipped inside shape'],
          guiStep: '33 / 60', guiTok: '265K', guiStatus: 'Styling',
          guiLog: ['GUI', '11 clicks through Fill Color & Edge Style dropdown menus'],
          hybStep: '6', hybTok: '48K', hybStatus: 'CLI Graph Edit',
          hybVis: '⚡ Added cylinder "Cache Layer" at (380, 180) + orthogonal connectors',
          hybTerm: '$ cli-anything-drawio --json --project flow.drawio shape add cylinder --label "Cache Layer" --x 380 --y 180 --width 110 --height 60\n$ cli-anything-drawio --json --project flow.drawio connect add n2 c9 --label "lookup" --style orthogonal',
          hybLog: ['CLI', 'Chain shape_add + shape_style (#dc2626) + connect_add in 3 CLI calls']
        },
        {
          cursor: [45, 76],
          guiSearch: 'File → Export as → PNG...',
          guiRows: ['Overwrite modal dialog', 'Wrong page exported'],
          guiStep: '52 / 60', guiTok: '410K', guiStatus: 'Dialog Stuck',
          guiFail: true,
          guiLog: ['WARN', 'Stuck in OS file-picker path input; connector detached from target'],
          hybStep: '9', hybTok: '74K', hybStatus: 'Score: 0.96 ✓',
          hybDone: true,
          hybVis: '🏆 Visual canvas inspected & crisp PNG rendered with --overwrite',
          hybTerm: '$ cli-anything-drawio --json --project flow.drawio export render out/architecture.png -f png --overwrite\n{"rc": 0, "exported": "out/architecture.png", "bytes": 84210}',
          hybLog: ['CLI', 'drawio_export_render + visual layout check → Terminate Success']
        }
      ]
    },
    vlc: {
      prompt: 'Rotate the upside-down nature video by 180 degrees, export the corrected MP4 file to disk, and leave the VLC Audio Effects equalizer panel open for inspection.',
      seed: 'Seed: 03_vlc_nature_video.mp4',
      winTitle: 'VLC Media Player — Adjustments & Effects',
      toolName: 'vlc-cli + ffmpeg',
      sidebar: ['Audio Effects', 'Video Effects', 'Geometry', 'Synchronization', 'Convert/Save'],
      activeSide: 2,
      frames: [
        {
          cursor: [38, 44],
          guiSearch: 'Tools → Effects and Filters',
          guiRows: ['Transform checkbox [✓] (view-only)', 'Stream output transcode missing'],
          guiStep: '18 / 60', guiTok: '142K', guiStatus: 'Filter Dialog',
          guiLog: ['GUI', 'Toggles Geometry Transform in UI (playback-only, does not export file)'],
          hybStep: '4', hybTok: '36K', hybStatus: 'Path-Steer Pivot',
          hybVis: '🧭 Path-Steer prior: use CLI transcode for persistent video rotation',
          hybTerm: '$ ffmpeg -y -i nature_raw.mp4 -vf "transpose=2,transpose=2" -c:a copy nature_fixed.mp4\n{"rc": 0, "output": "nature_fixed.mp4", "rotation": "180deg"}',
          hybLog: ['CLI', 'Pivots to deterministic CLI video rotation & lossless audio stream copy']
        },
        {
          cursor: [62, 72],
          guiSearch: 'Media → Convert / Save...',
          guiRows: ['Codec profile mismatch', 'Filter flag not persisted to output'],
          guiStep: '46 / 60', guiTok: '318K', guiStatus: 'Stuck in Modal',
          guiFail: true,
          guiLog: ['WARN', 'Repeatedly searches Convert/Save filter sub-tabs; fails to export rotated video'],
          hybStep: '9', hybTok: '82K', hybStatus: 'Score: 0.95 ✓',
          hybDone: true,
          hybVis: '🏆 Corrected MP4 opened in VLC + GUI opens Audio Effects Equalizer tab',
          hybTerm: '$ vlc-cli open_media_file nature_fixed.mp4\n# Switched to GUI: Ctrl+E → Audio Effects tab visually verified open',
          hybLog: ['GUI', 'Open corrected video & navigate to Audio Effects panel → Success']
        }
      ]
    },
    audacity: {
      prompt: 'Import intro_voice.wav onto a new track, normalize peak amplitude to -1.0 dB, apply a 1.5s fade-out on the final 2 seconds, add a "Outro" label, and export mastered WAV.',
      seed: 'Seed: podcast_episode.aup3',
      winTitle: 'Audacity — Multi-Track Timeline',
      toolName: 'cli-anything-audacity-live',
      sidebar: ['File / Import', 'Select Region', 'Effect → Volume', 'Fades', 'Tracks / Labels'],
      activeSide: 2,
      frames: [
        {
          cursor: [44, 58],
          guiSearch: 'Dragging timeline selection...',
          guiRows: ['Selection: 01:42.18 – 01:44.03 (imprecise)', 'Effect menu scrolling...'],
          guiStep: '24 / 60', guiTok: '196K', guiStatus: 'Pixel Dragging',
          guiLog: ['GUI', 'Pixel-level drag on waveform misses exact 2.00s tail boundary'],
          hybStep: '4', hybTok: '31K', hybStatus: 'Live Pipe CLI',
          hybVis: '🎵 Live Mod-Script-Pipe connected to running Audacity GUI session',
          hybTerm: '$ cli-anything-audacity-live import --file intro_voice.wav\n$ cli-anything-audacity-live select_all && cli-anything-audacity-live normalize --peak -1.0',
          hybLog: ['CLI', 'Import track + exact -1.0 dB normalization over live GUI project']
        },
        {
          cursor: [58, 74],
          guiSearch: 'Export Audio modal...',
          guiRows: ['Label track misaligned', 'Sample rate dialog pending'],
          guiStep: '51 / 60', guiTok: '390K', guiStatus: 'Incomplete',
          guiFail: true,
          guiLog: ['WARN', 'Label timestamp off by 0.4s; export dialog left unconfirmed'],
          hybStep: '8', hybTok: '68K', hybStatus: 'Score: 0.815 Avg ✓',
          hybDone: true,
          hybVis: '🏆 Waveform visually verified in GUI + mastered WAV exported cleanly',
          hybTerm: '$ cli-anything-audacity-live select_time --start 102.0 --end 104.0\n$ cli-anything-audacity-live fade_out && cli-anything-audacity-live label_add --text "Outro"\n$ cli-anything-audacity-live export --output mastered.wav',
          hybLog: ['CLI', 'Exact time selection + fade_out + label_add + export → Verified!']
        }
      ]
    }
  };

  let activeScenarioKey = 'vscode';
  let activeFrameIdx = 0;
  let simPlaying = true;
  let simTimer = null;

  function renderSimulatorFrame() {
    const scen = SCENARIOS[activeScenarioKey];
    const frame = scen.frames[activeFrameIdx];

    document.getElementById('simTaskPrompt').textContent = scen.prompt;
    document.getElementById('simSeedBadge').textContent = scen.seed;
    document.getElementById('guiWindowTitle').textContent = scen.winTitle;
    document.getElementById('activeToolName').textContent = scen.toolName;

    // GUI-only counters
    document.getElementById('guiStepCount').textContent = frame.guiStep;
    document.getElementById('guiTokenCount').textContent = frame.guiTok;
    const guiPill = document.getElementById('guiRewardPill');
    guiPill.textContent = frame.guiStatus;
    guiPill.className = 'counter-pill status-pill' + (frame.guiFail ? ' fail' : '');

    // Mock Desktop Content
    const guiContent = document.getElementById('guiMockContent');
    guiContent.innerHTML = `
      <div class="mock-sidebar">
        ${scen.sidebar.map((s, i) => `<div class="${i === scen.activeSide ? 'active-item' : ''}">${s}</div>`).join('')}
      </div>
      <div class="mock-main-panel">
        <div class="mock-search-box">🔍 ${frame.guiSearch}</div>
        ${frame.guiRows.map(r => `<div class="mock-row-item"><span>${r}</span><span>⋯</span></div>`).join('')}
      </div>
    `;

    // Move animated cursor + ping
    const cursor = document.getElementById('simCursor');
    const ripple = document.getElementById('cursorRipple');
    cursor.style.left = `${frame.cursor[0]}%`;
    cursor.style.top = `${frame.cursor[1]}%`;
    ripple.classList.remove('ping');
    void ripple.offsetWidth;
    ripple.classList.add('ping');

    // Hybrid counters & screen
    document.getElementById('hybStepCount').textContent = frame.hybStep;
    document.getElementById('hybTokenCount').textContent = frame.hybTok;
    const hybPill = document.getElementById('hybRewardPill');
    hybPill.textContent = frame.hybStatus;
    hybPill.className = 'counter-pill status-pill ok';

    document.getElementById('hybridVisualState').innerHTML = `<span>${frame.hybVis}</span>`;
    document.getElementById('hybridTerminalScreen').textContent = frame.hybTerm;

    // Action logs up to current frame
    const guiLogEl = document.getElementById('guiActionLog');
    const hybLogEl = document.getElementById('hybActionLog');
    guiLogEl.innerHTML = scen.frames.slice(0, activeFrameIdx + 1).map((f, idx) => {
      const cls = f.guiLog[0] === 'WARN' ? 'warn' : 'gui';
      return `<div class="log-entry"><span class="log-tag ${cls}">#${idx + 1} ${f.guiLog[0]}</span><span>${f.guiLog[1]}</span></div>`;
    }).join('');
    hybLogEl.innerHTML = scen.frames.slice(0, activeFrameIdx + 1).map((f, idx) => {
      const cls = f.hybLog[0] === 'CLI' ? 'cli' : 'gui';
      return `<div class="log-entry"><span class="log-tag ${cls}">#${idx + 1} ${f.hybLog[0]}</span><span>${f.hybLog[1]}</span></div>`;
    }).join('');
    guiLogEl.scrollTop = guiLogEl.scrollHeight;
    hybLogEl.scrollTop = hybLogEl.scrollHeight;

    // Timeline step buttons
    const tlWrap = document.getElementById('simTimelineSteps');
    tlWrap.innerHTML = scen.frames.map((_, idx) =>
      `<button type="button" class="tl-step-btn ${idx === activeFrameIdx ? 'active' : ''}" data-frame="${idx}">Phase ${idx + 1}</button>`
    ).join('');
    tlWrap.querySelectorAll('.tl-step-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        activeFrameIdx = Number(btn.dataset.frame);
        renderSimulatorFrame();
        resetSimInterval();
      });
    });
  }

  function stepSimulator() {
    const scen = SCENARIOS[activeScenarioKey];
    activeFrameIdx = (activeFrameIdx + 1) % scen.frames.length;
    renderSimulatorFrame();
  }

  function resetSimInterval() {
    if (simTimer) clearInterval(simTimer);
    if (simPlaying) {
      simTimer = setInterval(stepSimulator, 3400);
    }
  }

  function initSimulator() {
    document.querySelectorAll('#simScenarioTabs .sim-tab').forEach(tab => {
      tab.addEventListener('click', () => {
        document.querySelectorAll('#simScenarioTabs .sim-tab').forEach(t => t.classList.remove('active'));
        tab.classList.add('active');
        activeScenarioKey = tab.dataset.scenario;
        activeFrameIdx = 0;
        renderSimulatorFrame();
        resetSimInterval();
      });
    });

    const playBtn = document.getElementById('simPlayPause');
    playBtn.addEventListener('click', () => {
      simPlaying = !simPlaying;
      document.getElementById('simPlayIcon').textContent = simPlaying ? '⏸' : '▶';
      document.getElementById('simPlayLabel').textContent = simPlaying ? 'Playing' : 'Paused';
      resetSimInterval();
    });

    document.getElementById('simRestart').addEventListener('click', () => {
      activeFrameIdx = 0;
      renderSimulatorFrame();
      resetSimInterval();
    });

    renderSimulatorFrame();
    resetSimInterval();
  }

  /* ------------------------------------------------------------------------
     4. 16 DESKTOP APPLICATIONS & 404 CLI COMMAND REGISTRY (APPENDIX B & C)
     ------------------------------------------------------------------------ */
  const APPS_DATA = [
    {
      id: 'gimp', name: 'GIMP', icon: '🎨', cmds: 46, source: 'osworld',
      category: 'Creative & Interactive', domain: 'Image Editing', seed: '.xcf (85 seeds)',
      bench: 'OSWorld Hybrid SR', baseScore: 26.9, oursScore: 42.3, unit: '%',
      summary: 'Live Script-Fu & raster backend driving the running GUI canvas while returning structured JSON across layers, filters, histograms, and exports.',
      tools: ['project_open', 'canvas_resize', 'canvas_crop', 'layer_new', 'layer_duplicate', 'layer_flatten', 'filter_add', 'draw_text', 'media_histogram', 'live_canvas_info', 'export_render', 'session_undo'],
      example: '$ cli-anything-gimp --json --project poster.xcf layer_set --id banner --opacity 92\n$ cli-anything-gimp --json --project poster.xcf live_export_render out/poster_final.png'
    },
    {
      id: 'blender', name: 'Blender', icon: '🧊', cmds: 45, source: 'extension',
      category: 'Creative & Interactive', domain: '3D Modelling', seed: '.blend',
      bench: 'CUA-Verse Score', baseScore: 12.5, oursScore: 39.8, unit: ' pts',
      summary: 'Bounded headless bpy harness with full read/write access to native .blend scenes—covering meshes, materials, modifiers, cameras, lights, keyframes, and rendering.',
      tools: ['scene_info', 'object_add', 'object_transform', 'material_create', 'material_assign', 'modifier_add', 'camera_set_active', 'light_add', 'animation_keyframe', 'render_settings', 'render_execute'],
      example: '$ cli-anything-blender --json --project product.blend modifier_add --object "CoverMesh" --type SUBSURF --levels 2\n$ cli-anything-blender --json --project product.blend render_execute -o render/turntable.png'
    },
    {
      id: 'qgis', name: 'QGIS', icon: '🗺️', cmds: 38, source: 'extension',
      category: 'Technical & Web', domain: 'Geospatial Analysis', seed: '.qgz (21 seeds)',
      bench: 'CUA-Verse Score', baseScore: 19.0, oursScore: 56.5, unit: ' pts',
      summary: 'Bounded PyQGIS operations over native .qgs/.qgz projects with optional GUI sync for vector layers,CRS projection, graduated styling, print layouts, and PDF map export.',
      tools: ['project_set_crs', 'layer_create_vector', 'layer_style_graduated', 'layer_filter_attribute', 'feature_add_point', 'layout_create', 'layout_add_map', 'layout_add_legend', 'process_run', 'export_pdf'],
      example: '$ qgis-cli --project city_transit.qgz layer_style_graduated --layer "Stations" --field "ridership" --classes 5\n$ qgis-cli --project city_transit.qgz export_pdf --layout "OverviewMap" -o transit_report.pdf'
    },
    {
      id: 'zotero', name: 'Zotero', icon: '📚', cmds: 38, source: 'extension',
      category: 'Office & Knowledge', domain: 'Reference Management', seed: 'Library (221 seeds)',
      bench: 'CUA-Verse Score', baseScore: 21.0, oursScore: 62.5, unit: ' pts',
      summary: 'Operates on seeded Zotero profiles via local SQLite, connector, and Local API—supporting collection trees, bibliography generation, tag filtering, and notes.',
      tools: ['app_enable_local_api', 'collection_tree', 'collection_create', 'item_find', 'item_citation', 'item_bibliography', 'item_move_to_collection', 'note_add', 'search_items', 'tag_items', 'import_file'],
      example: '$ cli-anything-zotero --json item_find --query "computer use agents"\n$ cli-anything-zotero --json item_bibliography --collection "Hybrid-CUA" --style ieee -o refs.bib'
    },
    {
      id: 'obs', name: 'OBS Studio', icon: '🎥', cmds: 36, source: 'extension',
      category: 'Media & Playback', domain: 'Screen Recording & Broadcast', seed: '.json (61 seeds)',
      bench: 'CUA-Verse Score', baseScore: 18.5, oursScore: 60.5, unit: ' pts',
      summary: 'Typed scene, source, audio mixer, filter, transition, and output serializer directly targeting native OBS scene collections.',
      tools: ['scene_add', 'scene_set_active', 'source_add', 'source_transform', 'filter_add', 'audio_volume', 'audio_mute', 'transition_duration', 'output_recording', 'output_settings'],
      example: '$ cli-anything-obs-studio --json --project studio.json audio_volume --source "Desktop Audio" --db -6.0\n$ cli-anything-obs-studio --json --project studio.json transition_set_active --name "Fade" --duration 350'
    },
    {
      id: 'writer', name: 'LibreOffice Writer', icon: '📝', cmds: 30, source: 'osworld',
      category: 'Office & Knowledge', domain: 'Word Processing', seed: '.odt (17 seeds)',
      bench: 'OSWorld Hybrid SR', baseScore: 34.8, oursScore: 52.2, unit: '%',
      summary: 'ODF-backed rich document manipulation over the live LibreOffice UNO bridge for headings, tables, cell styling, paragraph styles, and PDF export.',
      tools: ['document_open', 'writer_add_heading', 'writer_add_paragraph', 'writer_add_table', 'writer_table_set_cell', 'writer_table_set_row_background', 'style_modify', 'style_apply', 'export_render'],
      example: '$ cli-anything-libreoffice --json --project report.odt writer_table_set_row_background --table 0 --row 0 --color "#dbeafe"\n$ cli-anything-libreoffice --json --project report.odt export_render report.pdf -f pdf'
    },
    {
      id: 'kdenlive', name: 'Kdenlive', icon: '🎬', cmds: 29, source: 'extension',
      category: 'Media & Playback', domain: 'Non-Linear Video Editing', seed: '.kdenlive (30 seeds)',
      bench: 'CUA-Verse Score', baseScore: 16.5, oursScore: 59.0, unit: ' pts',
      summary: 'Native MLT XML timeline editor paired with melt rendering—supporting media bin imports, multi-track clip trimming/splitting, transitions, and timeline guides.',
      tools: ['bin_import', 'timeline_add_track', 'timeline_add_clip', 'timeline_trim', 'timeline_split', 'timeline_move', 'filter_add', 'transition_add', 'guide_add', 'export_xml'],
      example: '$ cli-anything-kdenlive --json --project edit.kdenlive timeline_trim --clip c3 --in 00:00:02.00 --out 00:00:14.50\n$ cli-anything-kdenlive --json --project edit.kdenlive guide_add --frame 360 --label "Chapter 2"'
    },
    {
      id: 'godot', name: 'Godot Engine', icon: '🕹️', cmds: 26, source: 'extension',
      category: 'Creative & Interactive', domain: 'Game Development', seed: '.tscn (21 seeds)',
      bench: 'CUA-Verse Score', baseScore: 15.0, oursScore: 46.0, unit: ' pts',
      summary: 'Manipulates Godot .tscn scenes, GDScript files, input maps, Control anchors, and export presets via engine CLI conventions.',
      tools: ['project_info', 'project_set_setting', 'project_add_input_action', 'scene_create', 'scene_add_node', 'scene_set_property', 'script_validate', 'script_write', 'export_build'],
      example: '$ godot-cli --project platformer/ scene_set_property --scene Main.tscn --node "Player" --prop "speed" --value 420\n$ godot-cli --project platformer/ script_validate --script scripts/player.gd'
    },
    {
      id: 'drawio', name: 'Draw.io', icon: '📐', cmds: 25, source: 'extension',
      category: 'Creative & Interactive', domain: 'Diagramming', seed: '.drawio (61 seeds)',
      bench: 'CUA-Verse Score', baseScore: 22.5, oursScore: 59.8, unit: ' pts',
      summary: 'Constrained mxGraph XML diagram toolset exposing multi-page management, typed shapes, styling keys, orthogonal connectors, and desktop PNG/SVG/PDF export.',
      tools: ['drawio_project_info', 'drawio_page_add', 'drawio_shape_add', 'drawio_shape_move', 'drawio_shape_style', 'drawio_connect_add', 'drawio_connect_style', 'drawio_export_render'],
      example: '$ cli-anything-drawio --json --project arch.drawio shape add cylinder --label "Redis" --x 340 --y 200 --width 100 --height 60\n$ cli-anything-drawio --json --project arch.drawio export render arch.svg -f svg --overwrite'
    },
    {
      id: 'audacity', name: 'Audacity', icon: '🎧', cmds: 16, source: 'extension',
      category: 'Media & Playback', domain: 'Audio Editing', seed: '.aup3 (43 seeds)',
      bench: 'CUA-Verse Score', baseScore: 26.0, oursScore: 81.5, unit: ' pts',
      summary: 'Live Mod-Script-Pipe bridge treating the active Audacity GUI window as the source of truth for selections, normalization, fades, pitch/speed, and labels.',
      tools: ['import', 'track_new', 'get_info', 'select_all', 'select_time', 'select_tracks', 'amplify', 'normalize', 'fade_in', 'fade_out', 'change_pitch', 'label_add', 'export'],
      example: '$ cli-anything-audacity-live select_time --start 12.5 --end 28.0\n$ cli-anything-audacity-live normalize --peak -1.0 && cli-anything-audacity-live export -o master.wav'
    },
    {
      id: 'chrome', name: 'Chrome (DOMShell)', icon: '🌐', cmds: 15, source: 'osworld',
      category: 'Technical & Web', domain: 'Web Browsing', seed: 'Profile (13 seeds)',
      bench: 'OSWorld Hybrid SR', baseScore: 23.9, oursScore: 37.0, unit: '%',
      summary: 'Restricted Chrome DOM & accessibility-tree shell (DOMShell) mounting live web pages as navigable filesystem nodes alongside click/type actions.',
      tools: ['page_open', 'page_reload', 'page_info', 'fs_ls', 'fs_cd', 'fs_cat', 'fs_grep', 'fs_pwd', 'act_click', 'act_type', 'session_daemon_start'],
      example: '$ cli-anything-browser --json page_open "http://localhost:3000/dashboard"\n$ cli-anything-browser --json fs_grep "Invoice #1042" && cli-anything-browser --json act_click --ref node_48'
    },
    {
      id: 'impress', name: 'LibreOffice Impress', icon: '📊', cmds: 14, source: 'osworld',
      category: 'Office & Knowledge', domain: 'Presentations', seed: '.odp (20 seeds)',
      bench: 'OSWorld Hybrid SR', baseScore: 27.7, oursScore: 31.8, unit: '%',
      summary: 'Native .odp slide deck creation, reordering, duplication, element insertion, and PDF rendering over ODF/UNO.',
      tools: ['document_info', 'impress_list_slides', 'impress_add_slide', 'impress_duplicate_slide', 'impress_move_slide', 'impress_set_content', 'impress_add_element', 'export_render'],
      example: '$ cli-anything-libreoffice_impress --json --project pitch.odp impress_move_slide --from 4 --to 1\n$ cli-anything-libreoffice_impress --json --project pitch.odp export_render deck.pdf -f pdf'
    },
    {
      id: 'vscode', name: 'VS Code', icon: '💻', cmds: 13, source: 'osworld',
      category: 'Technical & Web', domain: 'Code Editing', seed: 'Workspace (15 seeds)',
      bench: 'OSWorld Hybrid SR', baseScore: 26.1, oursScore: 43.5, unit: '%',
      summary: 'Wraps the native code binary for precise line:col navigation, 2-way diffs, 3-way merges, extension management, and direct User settings/keybindings access.',
      tools: ['vscode_open', 'vscode_goto', 'vscode_diff', 'vscode_merge', 'vscode_add_folder', 'vscode_install_extension', 'vscode_list_extensions', 'vscode_open_user_settings_json'],
      example: '$ code --reuse-window --goto src/agent/runner.py:142:8\n$ code --list-extensions --show-versions'
    },
    {
      id: 'vlc', name: 'VLC Media Player', icon: '▶️', cmds: 13, source: 'osworld',
      category: 'Media & Playback', domain: 'Media Playback & Transcode', seed: 'Media (39 seeds)',
      bench: 'OSWorld Hybrid SR', baseScore: 29.4, oursScore: 37.4, unit: '%',
      summary: 'Direct vlc and headless cvlc commands for timestamp-accurate playback, paused segment inspection, frame snapshots, and MP3/WAV/MP4 conversion.',
      tools: ['open_media_file', 'open_media_at_time', 'play_fullscreen', 'play_paused_segment', 'snapshot_frame', 'convert_audio_mp3', 'convert_video_mp4', 'reset_user_config'],
      example: '$ vlc-cli snapshot_frame --input lecture.mp4 --time 00:04:15 -o slide_frame.png\n$ vlc-cli convert_audio_mp3 --input lecture.mp4 -o lecture_audio.mp3'
    },
    {
      id: 'calc', name: 'LibreOffice Calc', icon: '📈', cmds: 10, source: 'osworld',
      category: 'Office & Knowledge', domain: 'Spreadsheets', seed: '.ods (68 seeds)',
      bench: 'OSWorld Hybrid SR', baseScore: 8.5, oursScore: 18.8, unit: '%',
      summary: 'Bounded sheet and formula/cell read-write operations over ODF/UNO, paired with visual chart and conditional formatting verification in the Calc GUI.',
      tools: ['document_info', 'calc_list_sheets', 'calc_add_sheet', 'calc_rename_sheet', 'calc_get_cell', 'calc_set_cell', 'export_presets', 'export_render'],
      example: '$ cli-anything-libreoffice_calc --json --project budget.ods calc_set_cell --sheet "Q4" --cell "F18" --formula "=SUM(F2:F17)"\n$ cli-anything-libreoffice_calc --json --project budget.ods document_save'
    },
    {
      id: 'thunderbird', name: 'Thunderbird', icon: '✉️', cmds: 10, source: 'osworld',
      category: 'Technical & Web', domain: 'Email & PIM', seed: 'Profile (6 seeds)',
      bench: 'OSWorld Hybrid SR', baseScore: 33.3, oursScore: 73.3, unit: '%',
      summary: 'Profile-aware mail, address book, calendar, and pre-populated attachment/CC/BCC composition commands synchronized with the benchmark user profile (+40.0 pts gain!).',
      tools: ['app_open', 'open_mail', 'open_addressbook', 'open_calendar', 'compose_email', 'compose_cc_bcc', 'compose_attachment', 'mailto_email', 'xdg_email'],
      example: '$ thunderbird-cli compose_attachment --to "team@lab.org" --subject "Weekly Digest" --attachment report.pdf'
    }
  ];

  const APP_ICON_MAP = {
    gimp: 'assets/icons/gimp.png',
    blender: 'assets/icons/blender.png',
    qgis: 'assets/icons/qgis.png',
    zotero: 'assets/icons/zotero.png',
    obs: 'assets/icons/obs_studio.png',
    writer: 'assets/icons/libreoffice_writer.png',
    kdenlive: 'assets/icons/kdenlive.png',
    godot: 'assets/icons/godot.png',
    drawio: 'assets/icons/drawio.png',
    audacity: 'assets/icons/audacity.png',
    chrome: 'assets/icons/chrome.png',
    impress: 'assets/icons/libreoffice_impress.png',
    vscode: 'assets/icons/vscode.png',
    vlc: 'assets/icons/vlc.png',
    calc: 'assets/icons/libreoffice_calc.png',
    thunderbird: 'assets/icons/thunderbird.png'
  };

  const DARK_ICON_IDS = new Set(['obs', 'audacity', 'gimp']);

  let selectedAppId = 'blender';
  let currentAppFilter = 'all';

  function appIconHtml(app, cls = 'app-icon-img') {
    const src = APP_ICON_MAP[app.id] || 'assets/icon.png';
    const darkCls = DARK_ICON_IDS.has(app.id) ? ' icon-halo' : '';
    return `<img src="${src}" alt="${app.name}" class="${cls}${darkCls}" loading="lazy" />`;
  }

  function selectApp(appId) {
    selectedAppId = appId;
    const app = APPS_DATA.find(a => a.id === appId) || APPS_DATA[0];

    document.querySelectorAll('.app-tile').forEach(el => {
      el.classList.toggle('selected', el.dataset.appId === app.id);
    });

    document.getElementById('inspIcon').innerHTML = appIconHtml(app, 'insp-icon-img');
    document.getElementById('inspOrigin').textContent = app.source === 'extension' ? 'CUA-Universe Extension' : 'OSWorld + App-Forge CLI';
    document.getElementById('inspSeed').textContent = `Seed: ${app.seed}`;
    document.getElementById('inspTitle').textContent = app.name;
    document.getElementById('inspDomain').textContent = `${app.domain} · ${app.category}`;
    document.getElementById('inspCount').textContent = app.cmds;
    document.getElementById('inspSummary').textContent = app.summary;

    document.getElementById('inspBenchName').textContent = app.bench;
    document.getElementById('inspBaseVal').textContent = `${app.baseScore}${app.unit}`;
    document.getElementById('inspOursVal').textContent = `${app.oursScore}${app.unit}`;
    document.getElementById('inspBarBase').style.width = `${app.baseScore}%`;
    document.getElementById('inspBarOurs').style.width = `${app.oursScore}%`;

    document.getElementById('inspFamilies').innerHTML = app.tools
      .map(t => `<span class="cmd-pill">${t}</span>`)
      .join('');
    document.getElementById('inspCliExample').textContent = app.example;
  }

  function renderAppsGrid() {
    const grid = document.getElementById('appsGrid');
    const filtered = APPS_DATA.filter(app => {
      if (currentAppFilter === 'all') return true;
      if (currentAppFilter === 'extension' || currentAppFilter === 'osworld') return app.source === currentAppFilter;
      return app.category === currentAppFilter;
    });

    grid.innerHTML = filtered.map(app => `
      <button type="button" class="app-tile ${app.id === selectedAppId ? 'selected' : ''}" data-app-id="${app.id}">
        <div class="app-tile-head">
          <div class="app-icon-box">${appIconHtml(app)}</div>
          <span class="app-source-dot ${app.source === 'extension' ? 'src-ext' : 'src-osw'}">
            ${app.source === 'extension' ? 'NEW' : 'OSW+CLI'}
          </span>
        </div>
        <div class="app-tile-name">${app.name}</div>
        <div class="app-tile-meta">
          <span class="app-tile-domain">${app.domain}</span>
          <span class="app-tile-cmds">${app.cmds}</span>
        </div>
      </button>
    `).join('');

    grid.querySelectorAll('.app-tile').forEach(tile => {
      tile.addEventListener('click', () => selectApp(tile.dataset.appId));
    });

    if (!filtered.some(a => a.id === selectedAppId) && filtered.length) {
      selectApp(filtered[0].id);
    }
  }

  function initAppsExplorer() {
    renderAppsGrid();
    selectApp('blender');

    document.querySelectorAll('#appFilters .filter-chip').forEach(btn => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('#appFilters .filter-chip').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        currentAppFilter = btn.dataset.filter;
        renderAppsGrid();
      });
    });
  }

  /* ------------------------------------------------------------------------
     5. INTERACTIVE BENCHMARK CHARTS (TABLES 1, 2, 3, 5)
     ------------------------------------------------------------------------ */
  const BENCHMARKS = {
    cuaverse: {
      title: 'CUA-Verse Benchmark (160 Hybrid GUI+CLI Tasks)',
      sub: '8 desktop apps × 20 held-out tasks · Scored by GPT-5.4 VLM Judge (κ = 0.94)',
      heatmapImg: 'assets/cua-verse.png',
      heatmapBadge: 'Paper Figure 3 · CUA-Verse App Heatmap',
      heatmapCaption: 'Figure 3: Application-level performance on the eight CUA-Verse applications.',
      metrics: [
        { key: 'score', label: 'Score ↑', max: 0.85, fmt: v => v.toFixed(3) },
        { key: 'steps', label: 'Avg Steps ↓', max: 60, fmt: v => `${v.toFixed(1)}` },
        { key: 'tokens', label: 'Tokens (K) ↓', max: 680, fmt: v => `${v}K` }
      ],
      rows: [
        { name: 'GPT-5.5', tag: 'Closed', tier: 'prop', score: 0.768, steps: 23.1, tokens: 193 },
        { name: 'Seed2.1 Pro', tag: 'Closed', tier: 'prop', score: 0.599, steps: 40.1, tokens: 449 },
        { name: 'Ours (9B Hybrid)', tag: 'Open SOTA', tier: 'ours', score: 0.582, steps: 35.2, tokens: 255 },
        { name: 'Kimi K2.5 (Teacher)', tag: 'Closed', tier: 'prop', score: 0.522, steps: 21.1, tokens: 275 },
        { name: 'EvoCUA-8B', tag: 'Open', tier: 'open', score: 0.330, steps: 41.7, tokens: 377 },
        { name: 'Qwen3.5-9B (Base)', tag: 'Open Base', tier: 'open', score: 0.189, steps: 56.2, tokens: 643 }
      ],
      insightsTitle: 'Key Findings on CUA-Verse',
      insights: [
        '<strong>Surpasses its Teacher:</strong> Ours (9B) reaches <strong>0.582</strong>, beating Kimi K2.5 (0.522) by learning from verified upper-tail trajectories (Score ≥ 0.75).',
        '<strong>3.1× Base Score at −60% Tokens:</strong> Lifts Qwen3.5-9B from 0.189 → 0.582 while cutting tokens per episode from 643K → <strong>255K</strong> and steps by <strong>37%</strong>.',
        '<strong>Audio/Video Mastery:</strong> Dominates open models across 7/8 apps, reaching <strong>0.815</strong> on Audacity and <strong>0.605</strong> on OBS Studio.'
      ]
    },
    osworld: {
      title: 'OSWorld Controlled Hybrid Transfer (244 Tasks)',
      sub: 'Identical task instructions & official OSWorld verifiers · GUI+CLI vs. GUI-Only',
      heatmapImg: 'assets/os-world.png',
      heatmapBadge: 'Paper Figure 4 · OSWorld GUI vs. GUI+CLI',
      heatmapCaption: 'Figure 4: Per-application OSWorld scores across models and interfaces (GUI vs. GUI+CLI).',
      metrics: [
        { key: 'sr', label: 'GUI+CLI SR (%) ↑', max: 75, fmt: v => `${v.toFixed(1)}%` },
        { key: 'gainTasks', label: 'Net Newly Solved ↑', max: 45, fmt: v => `+${v} tasks` },
        { key: 'tokens', label: 'Token/Task (K) ↓', max: 620, fmt: v => `${v.toFixed(1)}K` }
      ],
      rows: [
        { name: 'GPT-5.5', tag: 'GUI: 66.8%', tier: 'prop', sr: 68.0, gainTasks: 3, tokens: 550.3 },
        { name: 'Seed2.1 Pro', tag: 'GUI: 55.7%', tier: 'prop', sr: 59.0, gainTasks: 8, tokens: 215.6 },
        { name: 'Kimi K2.5', tag: 'GUI: 53.7%', tier: 'prop', sr: 54.5, gainTasks: 2, tokens: 277.3 },
        { name: 'EvoCUA-8B', tag: 'GUI: 40.6%', tier: 'open', sr: 43.3, gainTasks: 7, tokens: 408.0 },
        { name: 'Ours (9B Hybrid)', tag: 'GUI: 23.4%', tier: 'ours', sr: 40.2, gainTasks: 41, tokens: 286.5 },
        { name: 'Qwen3.5-9B (Base)', tag: 'GUI: 21.7%', tier: 'open', sr: 24.6, gainTasks: 7, tokens: 596.1 }
      ],
      insightsTitle: 'Why Interface Access Alone Is Not Enough',
      insights: [
        '<strong>+41 Newly Solved Tasks (+16.8 pts):</strong> Adding CLI lifts our 9B model from 23.4% → <strong>40.2% SR</strong>, whereas untuned closed/open models gain only +2 to +8 tasks.',
        '<strong>2.35× Step Efficiency Gain:</strong> On jointly solved tasks, our model finishes in <strong>28.6 steps</strong> (fewest of any open model) and 286.5K tokens.',
        '<strong>Zero-Shot OOD Transfer (Table 5):</strong> Even an 8-app OOD-only LoRA (disjoint from OSWorld apps) improves 7/8 OSWorld apps zero-shot (+13.4 pts on Thunderbird).'
      ]
    },
    mcp: {
      title: 'Zero-Shot Generalization to OSWorld-MCP',
      sub: '244-task evaluation with 158 unseen MCP tools never shown during CUA-Universe training',
      heatmapImg: 'assets/Intro1.png',
      heatmapBadge: 'Cross-Interface Generalization',
      heatmapCaption: 'CUA-Universe orchestration skills transfer zero-shot to unseen MCP tool schemas.',
      metrics: [
        { key: 'sr', label: 'Success Rate (%) ↑', max: 40, fmt: v => `${v.toFixed(2)}%` },
        { key: 'tir', label: 'Tool-Use TIR (%) ↑', max: 35, fmt: v => `${v.toFixed(2)}%` },
        { key: 'acs', label: 'Avg Steps (ACS) ↓', max: 45, fmt: v => `${v.toFixed(2)}` }
      ],
      rows: [
        { name: 'Kimi K2.5†', tag: 'Closed', tier: 'prop', sr: 35.25, tir: 30.33, acs: 27.52 },
        { name: 'GPT-5.5†', tag: 'Closed', tier: 'prop', sr: 29.92, tir: 25.00, acs: 27.06 },
        { name: 'Ours (9B Hybrid)', tag: 'Zero-Shot MCP', tier: 'ours', sr: 28.69, tir: 23.36, acs: 27.25 },
        { name: 'Seed2.1 Pro†', tag: 'Closed', tier: 'prop', sr: 26.23, tir: 22.54, acs: 40.62 },
        { name: 'Qwen3.5-9B (Base)', tag: 'Open Base', tier: 'open', sr: 20.90, tir: 10.66, acs: 37.22 }
      ],
      insightsTitle: 'Unseen Tool-Space Generalization',
      insights: [
        '<strong>Surpasses Proprietary Seed2.1 Pro:</strong> Trained purely on CUA-Universe CLI tools, our 9B model beats Seed2.1 Pro on OSWorld-MCP (<strong>28.69%</strong> vs. 26.23% SR).',
        '<strong>2.2× Tool Invocation Accuracy (TIR):</strong> Jumps from 10.66% → <strong>23.36% TIR</strong>, proving the model learned general modality selection rather than memorizing syntax.',
        '<strong>−27% Steps & −30% Tokens:</strong> Reduces ACS from 37.22 → <strong>27.25</strong> and total run tokens from 125.68M → <strong>87.95M</strong>.'
      ]
    },
    ablation: {
      title: 'Path-Steer Rollout Ablation (320 Synthesized Tasks)',
      sub: 'Isolating efficiency-aware modality guidance under identical CLI tool access (Table 3)',
      heatmapImg: 'assets/steer-path-VLC.png',
      heatmapBadge: 'Paper Figure 7 · w/ vs. w/o Path-Steer',
      heatmapCaption: 'Figure 7: VLC trajectory w/ Path-Steer vs. w/o Path-Steer.',
      metrics: [
        { key: 'accept', label: 'Accept Rate (≥0.75) ↑', max: 0.65, fmt: v => `${(v * 100).toFixed(0)}%` },
        { key: 'mean', label: 'Mean Judge Score ↑', max: 0.85, fmt: v => v.toFixed(2) },
        { key: 'cost', label: 'Avg Cost / Task ($) ↓', max: 0.38, fmt: v => `$${v.toFixed(2)}` }
      ],
      rows: [
        { name: 'Seed2.1 Pro w/ Path-Steer', tag: '+9 pts yield', tier: 'ours', accept: 0.54, mean: 0.75, cost: 0.29 },
        { name: 'Seed2.1 Pro w/o Steer', tag: 'Unsteered', tier: 'open', accept: 0.45, mean: 0.67, cost: 0.33 },
        { name: 'Kimi K2.5 w/ Path-Steer', tag: '+7 pts yield', tier: 'ours', accept: 0.51, mean: 0.71, cost: 0.26 },
        { name: 'Kimi K2.5 w/o Steer', tag: 'Unsteered', tier: 'open', accept: 0.44, mean: 0.63, cost: 0.31 }
      ],
      insightsTitle: 'Path-Steer & Judge Reliability',
      insights: [
        '<strong>Higher Yield, Lower Rollout Cost:</strong> Raises trajectory acceptance (+7 to +9 pts) while cutting steps (26.7 → 22.8) and API cost ($0.31 → <strong>$0.26</strong>).',
        '<strong>Cross-Backbone Generalization:</strong> Identical steering priors boost both Kimi K2.5 and Seed2.1 Pro without low-level action scripts.',
        '<strong>Human-Verified VLM Judge:</strong> Across 960 blind-annotated trajectories (Table 7), GPT-5.4 achieves <strong>99.0% precision</strong> and <strong>Cohen’s κ = 0.94</strong>.'
      ]
    }
  };

  let currentBenchKey = 'cuaverse';
  let currentMetricIdx = 0;

  function renderBenchmark() {
    const b = BENCHMARKS[currentBenchKey];
    const m = b.metrics[currentMetricIdx] || b.metrics[0];

    document.getElementById('benchChartTitle').textContent = b.title;
    document.getElementById('benchChartSub').textContent = b.sub;

    // Metric toggle pills
    const toggleEl = document.getElementById('benchMetricToggle');
    toggleEl.innerHTML = b.metrics.map((met, i) =>
      `<button type="button" class="metric-opt ${i === currentMetricIdx ? 'active' : ''}" data-midx="${i}">${met.label}</button>`
    ).join('');
    toggleEl.querySelectorAll('.metric-opt').forEach(btn => {
      btn.addEventListener('click', () => {
        currentMetricIdx = Number(btn.dataset.midx);
        renderBenchmark();
      });
    });

    // Bars
    const stage = document.getElementById('benchBarsStage');
    stage.innerHTML = b.rows.map(r => {
      const val = r[m.key];
      const pct = Math.min(100, Math.max(6, (val / m.max) * 100));
      const isOurs = r.tier === 'ours';
      return `
        <div class="bar-item">
          <div class="bar-model-label ${isOurs ? 'is-ours' : ''}">
            <span>${r.name}</span>
            <span class="model-tag">${r.tag}</span>
          </div>
          <div class="bar-track">
            <div class="bar-fill tier-${r.tier}" style="width: ${pct}%"></div>
          </div>
          <div class="bar-val ${isOurs ? 'is-ours' : ''}">${m.fmt(val)}</div>
        </div>
      `;
    }).join('');

    // Insights
    document.getElementById('benchInsightCard').innerHTML = `
      <h4>${b.insightsTitle}</h4>
      <ul class="insight-list">
        ${b.insights.map(item => `<li>${item}</li>`).join('')}
      </ul>
    `;

    // Heatmap preview
    document.getElementById('hmBadge').textContent = b.heatmapBadge;
    const hmImg = document.getElementById('hmPreviewImg');
    hmImg.src = b.heatmapImg;
    const hmZoom = document.getElementById('hmZoomBtn');
    const hmWrap = document.getElementById('hmImgTrigger');
    hmZoom.dataset.lightbox = b.heatmapImg;
    hmZoom.dataset.caption = b.heatmapCaption;
    hmWrap.dataset.lightbox = b.heatmapImg;
    hmWrap.dataset.caption = b.heatmapCaption;
  }

  function initBenchmarks() {
    document.querySelectorAll('#benchTabs .bench-tab').forEach(tab => {
      tab.addEventListener('click', () => {
        document.querySelectorAll('#benchTabs .bench-tab').forEach(t => t.classList.remove('active'));
        tab.classList.add('active');
        currentBenchKey = tab.dataset.bench;
        currentMetricIdx = 0;
        renderBenchmark();
      });
    });
    renderBenchmark();
  }

  /* ------------------------------------------------------------------------
     6. QUICKSTART COMMAND TABS & CLIPBOARD
     ------------------------------------------------------------------------ */
  const QS_COMMANDS = {
    install: {
      code: `git clone https://github.com/wwh0411/CUA-Universe.git
cd CUA-Universe

python3 -m pip install -r task_weave/requirements.txt
python3 -m pip install -r osworld/requirements.txt
python3 -m pip install -r benchmarks/osworld_mcp/requirements.txt

cp .env.example .env
./run osworld-quickstart`,
      desc: 'Installs Task-Weave, OSWorld runtime, and OSWorld-MCP dependencies, then runs the isolated VM environment smoke test.'
    },
    synth: {
      code: `# Synthesize seed-grounded hybrid GUI+CLI tasks with Task-Weave
./run rollout-synthesize --config task_weave/config.example.yaml

# Ground & verify materialized task packages with live ReAct refinement
./run rollout-verify --tasks-dir evaluation_examples/generated_tasks`,
      desc: 'Abstracts reusable operations over real desktop seed files, composes controllable chains, and validates feasibility in live VMs.'
    },
    rollout: {
      code: `# Collect efficiency-steered hybrid GUI+CLI trajectories via Path-Steer
./run rollout \\
  --model kimi-k2.5 \\
  --mode gui_cli \\
  --path-steer enabled \\
  --num-envs 32 \\
  --judge-threshold 0.75`,
      desc: 'Runs parallel hybrid rollouts across isolated 4-vCPU overlay VMs and harvests trajectories passing the GPT-5.4 VLM judge (≥ 0.75).'
    },
    eval: {
      code: `# Evaluate on CUA-Verse / OSWorld controlled hybrid protocol
./run osworld-eval --model cua-universe-9b --mode gui_cli --max-steps 60

# Zero-shot transfer evaluation on OSWorld-MCP (158 MCP tools)
./run mcp-eval --model cua-universe-9b --max-steps 50 --history-n 3`,
      desc: 'Evaluates prior-free cross-modality orchestration on CUA-Verse, OSWorld (GUI vs. GUI+CLI), and unseen OSWorld-MCP tools.'
    }
  };

  function initQuickstartAndCopy() {
    document.querySelectorAll('#qsCmdTabs .cmd-tab').forEach(tab => {
      tab.addEventListener('click', () => {
        document.querySelectorAll('#qsCmdTabs .cmd-tab').forEach(t => t.classList.remove('active'));
        tab.classList.add('active');
        const item = QS_COMMANDS[tab.dataset.cmd];
        document.getElementById('qsCodeBlock').textContent = item.code;
        document.getElementById('qsCmdDesc').textContent = item.desc;
      });
    });

    document.getElementById('copyQsBtn').addEventListener('click', (e) => {
      const text = document.getElementById('qsCodeBlock').textContent;
      navigator.clipboard.writeText(text);
      e.currentTarget.textContent = 'Copied ✓';
      setTimeout(() => { e.currentTarget.textContent = 'Copy'; }, 1800);
    });

    document.getElementById('copyBibBtn').addEventListener('click', () => {
      const bib = document.getElementById('bibtexContent').textContent;
      navigator.clipboard.writeText(bib);
      const label = document.getElementById('copyBibText');
      label.textContent = 'Copied to Clipboard ✓';
      setTimeout(() => { label.textContent = 'Copy BibTeX'; }, 2000);
    });
  }

  /* ------------------------------------------------------------------------
     7. SCROLL REVEAL, ANIMATED COUNTERS, 3D TILT, LIGHTBOX & LANGUAGE
     ------------------------------------------------------------------------ */
  function initScrollAndMotion() {
    const progress = document.getElementById('scrollProgress');
    const header = document.getElementById('siteHeader');
    const aura = document.getElementById('cursorAura');

    window.addEventListener('scroll', () => {
      const docH = document.documentElement.scrollHeight - window.innerHeight;
      const pct = docH > 0 ? (window.scrollY / docH) * 100 : 0;
      progress.style.width = `${pct}%`;
      header.classList.toggle('scrolled', window.scrollY > 24);
    }, { passive: true });

    window.addEventListener('pointermove', (e) => {
      if (aura) {
        aura.style.left = `${e.clientX}px`;
        aura.style.top = `${e.clientY}px`;
      }
    }, { passive: true });

    // IntersectionObserver for .reveal-up
    const revealObs = new IntersectionObserver((entries) => {
      entries.forEach(entry => {
        if (entry.isIntersecting) {
          entry.target.classList.add('visible');
          revealObs.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12 });

    document.querySelectorAll('.reveal-up').forEach(el => revealObs.observe(el));

    // Number Counters
    const counterObs = new IntersectionObserver((entries) => {
      entries.forEach(entry => {
        if (!entry.isIntersecting) return;
        const el = entry.target;
        counterObs.unobserve(el);
        const target = parseFloat(el.dataset.target);
        const decimals = parseInt(el.dataset.decimals || '0', 10);
        const dur = 1350;
        const start = performance.now();

        function tick(now) {
          const p = Math.min(1, (now - start) / dur);
          const eased = 1 - Math.pow(1 - p, 3);
          const cur = target * eased;
          el.textContent = decimals > 0
            ? cur.toFixed(decimals)
            : Math.round(cur).toLocaleString();
          if (p < 1) requestAnimationFrame(tick);
        }
        requestAnimationFrame(tick);
      });
    }, { threshold: 0.35 });

    document.querySelectorAll('.counter').forEach(el => counterObs.observe(el));

    // Subtle 3D Tilt on Cards
    document.querySelectorAll('.tilt-card').forEach(card => {
      card.addEventListener('pointermove', (e) => {
        const r = card.getBoundingClientRect();
        const x = (e.clientX - r.left) / r.width - 0.5;
        const y = (e.clientY - r.top) / r.height - 0.5;
        card.style.transform = `perspective(900px) rotateX(${(-y * 4.5).toFixed(2)}deg) rotateY(${(x * 4.5).toFixed(2)}deg) translateY(-2px)`;
      });
      card.addEventListener('pointerleave', () => {
        card.style.transform = '';
      });
    });

    // Lightbox Modal
    const modal = document.getElementById('lightboxModal');
    const modalImg = document.getElementById('lightboxImg');
    const modalCap = document.getElementById('lightboxCaption');

    document.addEventListener('click', (e) => {
      const trigger = e.target.closest('[data-lightbox]');
      if (trigger) {
        modalImg.src = trigger.dataset.lightbox;
        modalCap.textContent = trigger.dataset.caption || '';
        modal.classList.add('open');
        modal.setAttribute('aria-hidden', 'false');
      }
    });

    const closeModal = () => {
      modal.classList.remove('open');
      modal.setAttribute('aria-hidden', 'true');
    };
    document.getElementById('lightboxClose').addEventListener('click', closeModal);
    modal.addEventListener('click', (e) => {
      if (e.target === modal) closeModal();
    });
    window.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeModal();
    });

    // Bilingual EN / ZH Switcher
    document.getElementById('langToggle').addEventListener('click', () => {
      currentLang = currentLang === 'en' ? 'zh' : 'en';
      const dict = I18N[currentLang];
      document.querySelectorAll('[data-i18n]').forEach(el => {
        const key = el.dataset.i18n;
        if (dict[key]) el.innerHTML = dict[key];
      });
      document.querySelectorAll('[data-lang-ind]').forEach(ind => {
        ind.classList.toggle('lang-active', ind.dataset.langInd === currentLang);
      });
    });
  }

  /* Initialize Everything on DOM Ready */
  document.addEventListener('DOMContentLoaded', () => {
    initUniverseCanvas();
    initSimulator();
    initAppsExplorer();
    initBenchmarks();
    initQuickstartAndCopy();
    initScrollAndMotion();

    // Video showcase chapter seek buttons
    const showcaseVideo = document.getElementById('showcaseVideo');
    if (showcaseVideo) {
      document.querySelectorAll('.film-chap-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          showcaseVideo.currentTime = parseFloat(btn.dataset.seek || '0');
          showcaseVideo.play().catch(() => {});
        });
      });
    }
  });
})();
