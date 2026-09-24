---
name: gui-universe-launch
description: Use when user says "gui-universe launch APP_NAME [APP2...]" or "gui-universe launch all", or wants to start one or more GUI apps in the OSWorld VM using existing JSON configs. Loads per-app configs, merges them, resets VM once, verifies all apps are running.
---

# gui-universe-launch

Launch one or more GUI apps into the OSWorld VM by merging their existing JSON configs into a single environment.

## Trigger

- `gui-universe launch <app1> [app2] ...` — launch specific apps
- `gui-universe launch all` — launch all apps that have a deploy config

## Available Apps

Apps with deploy configs (usable by name or via `all`):

| App | Config file |
|-----|-------------|
| audacity | `${OSWORLD_ROOT}/evaluation_examples/examples/audacity/audacity-deploy-001.json` |
| blender | `${OSWORLD_ROOT}/evaluation_examples/examples/blender/blender-deploy-001.json` |
| drawio | `${OSWORLD_ROOT}/evaluation_examples/examples/drawio/drawio-deploy-001.json` |
| jupyterlab | `${OSWORLD_ROOT}/evaluation_examples/examples/jupyterlab/jupyterlab-deploy-001.json` |
| zoom | `${OSWORLD_ROOT}/evaluation_examples/examples/zoom/zoom-deploy-001.json` |

---

## VM 核心命令

### 1. 启动 VM（修改 qcow2）

先设置本机 OSWorld 路径和 VM 凭据。`OSWORLD_VM_PASSWORD` 不要写入仓库；公开测试镜像的默认凭据只适用于本地测试，不能用于生产。

```bash
export OSWORLD_ROOT="${OSWORLD_ROOT:-$HOME/OSWorld}"
export OSWORLD_QCOW2="${OSWORLD_QCOW2:-$OSWORLD_ROOT/docker_vm_data/Ubuntu.qcow2}"
export OSWORLD_VM_PASSWORD="${OSWORLD_VM_PASSWORD:?set the VM password in your shell}"
```

```bash
docker run -d --name osworld \
  --cap-add NET_ADMIN --device /dev/kvm \
  -p 8006:8006 -p 5000:5000 -p 9222:9222 -p 8080:8080 \
  --volume "$OSWORLD_QCOW2:/boot.qcow2" \
  happysixd/osworld-docker:latest
```

访问桌面：`http://localhost:8006/vnc.html`，密码使用 `$OSWORLD_VM_PASSWORD`。
关闭：`docker rm -f osworld`

### 2. 安装 app（永久写入 qcow2）

```bash
cd "$OSWORLD_ROOT" && conda activate osworld
python3 gui_launcher.py <app1> [app2] ...
```

等待 `✓ All apps running!`，VM 关机后修改自动写回 `Ubuntu.qcow2`。

### 3. 备份（分享给别人时用）

```bash
gzip -k "$OSWORLD_QCOW2"
```

---

## Phase 1: Resolve App List

If user says `all`, expand to all apps in the table above.

Otherwise, validate each app name against the table. If an app is not found, report error and stop.

## Phase 2: Launch

**Prerequisites:**
```bash
# Clean up stale containers first
docker ps -a --format "{{.ID}} {{.Image}}" | grep osworld | awk '{print $1}' | xargs -r docker stop | xargs -r docker rm

cd "$OSWORLD_ROOT"
```

Run the launcher:
```bash
python3 gui_launcher.py <app1> [app2] ...
```

`gui_launcher.py` will:
1. Load each app's JSON config
2. Merge all `config` steps sequentially into one task
3. Reset the VM once with the merged config
4. Verify each app's process via `evaluator.result.command`
5. Retry up to 3 times on failure (increasing sleep time each attempt)
6. Hold VM open — Ctrl+C to stop

## Phase 3: Confirm

Expected success output:
```
INFO:gui_launcher:✓ All apps running!
INFO:gui_launcher:VNC: http://localhost:8006/vnc.html  (password supplied by OSWORLD_VM_PASSWORD)
INFO:gui_launcher:VM is running. Press Ctrl+C to stop.
```

Report to user:
- Which apps are running
- VNC URL: `http://localhost:8006/vnc.html` (password: `$OSWORLD_VM_PASSWORD`)
- Screenshot saved as `launcher_attempt_N.png`

## Error Recovery

If an app fails after 3 attempts:
1. Check `launcher_attempt_N.png` for visual diagnosis
2. Check if the app's JSON config needs fixing (use `gui-universe-deploy` to regenerate it)
3. Re-run launcher after fixing the config
