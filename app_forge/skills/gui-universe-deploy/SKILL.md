---
name: gui-universe-deploy
description: Deploy any GUI application into an OSWorld Ubuntu VM. Use when user says "gui-universe deploy APP_NAME", "deploy APP_NAME to osworld", or wants to install/run a GUI app in the OSWorld environment. Handles web search for install method, generates OSWorld JSON config, executes deployment, and auto-retries on failure using exit codes and screenshots.
---

# gui-universe-deploy

Deploy a GUI application into OSWorld's Ubuntu VM with automatic error recovery.

## Trigger

`gui-universe deploy <AppName>` or `deploy <AppName> to osworld`

## Phase 1: Research

Web search to find the Linux installation method:

1. Search: `"<AppName> linux install x86_64 download"`
2. Search: `"<AppName> linux process name binary executable"`
3. Determine install type — **priority order: snap > apt > pip > tar.xz > deb > AppImage**
   - **snap first**: `snap search <app>` — fastest, no download timeout issues
   - **avoid wget for large files**: OSWorld server has 120s hard timeout; GitHub releases CDN is slow in VM
4. Note the exact download URL and binary/process name

Read `references/install-patterns.md` (relative to this SKILL.md's directory) to select the matching config template.

## Phase 2: Generate OSWorld JSON

Read `references/osworld-json-template.md` (relative to this SKILL.md's directory) for the full schema.

Key rules:
- `id`: `<app-lowercase>-deploy-001`
- `snapshot`: always `"ubuntu"`
- `config`: 每个 execute 步骤都加 `until` 参数验证成功 → launch → `sleep 10`
- **所有安装命令必须加 `until`**，安装失败会自动重试（最多5次）并抛异常，不会静默继续
- `evaluator.result.command`: `which <process-name> && pgrep -f <process-name>`（先验证安装，再匹配进程）
- Output path: `${OSWORLD_ROOT}/evaluation_examples/examples/<app>/<app>-deploy-001.json`

## Phase 3: Deploy & Execute

**Prerequisites — always run first:**
```bash
export OSWORLD_ROOT="${OSWORLD_ROOT:-$HOME/OSWorld}"
export OSWORLD_VM_PASSWORD="${OSWORLD_VM_PASSWORD:?set the VM password in your shell}"
conda activate osworld
cd "$OSWORLD_ROOT"
```

**CRITICAL: Never use `conda run -n osworld python3 ...`** — always activate the environment first, then run python3 directly. `conda run` does not properly inherit the environment.

The VM sudo password is supplied through `OSWORLD_VM_PASSWORD` and must not be committed. Setup commands run as `user` (no root). For deb/apt installs, substitute the shell value in `echo "$OSWORLD_VM_PASSWORD" | sudo -S <cmd>`.

Then run the deployment script:
```python
import json, logging
logging.basicConfig(level=logging.INFO)
from desktop_env.desktop_env import DesktopEnv  # correct import path
osworld_root = os.environ.get("OSWORLD_ROOT", os.path.expanduser("~/OSWorld"))

task_config = json.load(open(f"{osworld_root}/evaluation_examples/examples/<app>/<app>-deploy-001.json"))
env = DesktopEnv(provider_name="docker", action_space="pyautogui", require_a11y_tree=False)
obs = env.reset(task_config=task_config)
```

Check process after reset — **两步验证，防止误判安装器进程**：
```python
from desktop_env.evaluators.getters.general import get_vm_command_line

# Step 1: 验证二进制已安装（which 返回路径才算安装完成）
which = get_vm_command_line(env, {"command": "which <process-name>", "shell": True})
print("Binary exists:", which)  # 空 = 未安装，snap 还在跑

# Step 2: 确认进程运行中（which 通过后再查，避免匹配到安装器进程）
result = get_vm_command_line(env, {"command": "pgrep -f <process-name>", "shell": True})
print("Process PID:", result)  # 非空 = 运行中
```

**`get_vm_command_line` 是 OSWorld 官方函数**，底层调用 `/execute` HTTP 接口，返回 stdout 字符串。
也可以直接用原始接口（返回完整 dict）：
```python
import json, requests
r = requests.post(f"http://{env.vm_ip}:{env.server_port}/execute",
    headers={"Content-Type": "application/json"},
    data=json.dumps({"command": "ls /tmp/", "shell": True}), timeout=15)
result = r.json()
# result = {"returncode": 0, "output": "file1\nfile2\n", "error": "", "status": "success"}
print(result["output"])   # stdout
print(result["error"])    # stderr
print(result["returncode"])  # 0 = success
```

**注意：`/run_bash_script` 接口在部分 OSWorld 版本有 bug（`_append_event` 未定义），推荐用 `/execute`。**

**成功标准：`which` 有输出 AND `pgrep` 有输出 → 部署成功，进入 Phase 5。**

截图仅在失败时按需获取，用于辅助诊断（应用已安装但窗口未弹出不影响判定）：
```python
import io, subprocess, requests
from PIL import Image
port = subprocess.check_output(
    "docker ps --format '{{.Ports}}' | grep -oP '\\d+(?=->5000)' | head -1",
    shell=True).decode().strip() or "5001"
resp = requests.get(f"http://localhost:{port}/screenshot")
img = Image.open(io.BytesIO(resp.content))
img.save("/tmp/<app>_deploy_screenshot.png")
print("Screenshot saved to /tmp/<app>_deploy_screenshot.png")
```

## Phase 4: Error Recovery Loop (max 3 attempts)

After each attempt:

**Step 1 — 两步验证（先 which 确认安装完成，再 pgrep 确认进程运行）:**
- `which <app>` 有输出 + `pgrep -f <app>` 有输出 → proceed to Phase 5
- `which <app>` 无输出 → 安装未完成（snap/apt 还在跑或失败）
- `which <app>` 有输出但 `pgrep` 无输出 → 安装成功但启动失败 → go to Step 2

**⚠️ 陷阱：** `pgrep -f <app>` 在 snap 安装期间会匹配到 `snap install <app>` 进程，误报成功。必须先用 `which <app>` 确认二进制存在，才能信任 pgrep 的结果。

**Step 2 — screenshot diagnosis（仅在启动失败时按需执行）:**

运行 Phase 3 截图脚本，Read 截图文件辅助判断原因（crash 界面、权限弹窗等）。

**Decision tree:**
- Install/extract failed (exit code != 0) → analyze stderr → fix command → retry
- Process not found after launch → take screenshot → add flags → retry
- Download failed → check URL, add `-U "Mozilla/5.0"` → retry

**Common fixes:**
- Wrong tar flag → match `-xJf` / `-xjf` / `-xzf` to actual format
- Launch crash in Docker → add `--no-sandbox` or `--MOZ_DISABLE_CONTENT_SANDBOX`
- Slow startup → increase sleep to 20s

See `references/install-patterns.md` (relative to this SKILL.md's directory) for the full troubleshooting table.

**3次全部失败后必须：**
1. 列出每次尝试的安装方式和失败原因
2. 说明已排除的可能性
3. 给出明确的下一步建议（换安装方式 / 需要手动干预的具体步骤）
4. **不得声称部署成功，不得静默结束**

## Phase 5: Success Confirmation

When `which` + `pgrep` both return output：
1. Report:
   - Install method used
   - Any fixes applied during retry
   - Final JSON config path: `${OSWORLD_ROOT}/evaluation_examples/examples/<app>/<app>-deploy-001.json`
   - VNC URL: `http://localhost:<vnc-port>/vnc.html`（端口动态分配，从 Docker 日志 `VNC: XXXX` 获取；密码来自 `OSWORLD_VM_PASSWORD`）
