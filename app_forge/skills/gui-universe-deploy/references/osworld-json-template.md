# OSWorld JSON 任务配置模板

## 完整示例（带 until 验证）

```json
{
  "id": "<app>-deploy-001",
  "snapshot": "ubuntu",
  "instruction": "Install and start <App> application",
  "source": "gui_universe_deploy",
  "config": [
    {
      "type": "execute",
      "parameters": {
        "command": ["bash", "-c", "<安装命令> && echo 'INSTALL_OK'"],
        "shell": true,
        "until": {"stdout": "INSTALL_OK"}
      }
    },
    {
      "type": "execute",
      "parameters": {
        "command": ["bash", "-c", "DISPLAY=:0 <binary> > /tmp/<app>.log 2>&1 &"]
      }
    },
    {
      "type": "sleep",
      "parameters": {"seconds": 10}
    }
  ],
  "trajectory": "trajectories/<app>/",
  "related_apps": ["<app>"],
  "evaluator": {
    "func": "check_zotero_running",
    "expected": {},
    "result": {
      "type": "vm_command_line",
      "command": "which <process-name> && pgrep -f <process-name>",
      "shell": true
    }
  },
  "proxy": false,
  "fixed_ip": false,
  "possibility_of_env_change": "low"
}
```

## 字段说明

- `id`: `<app>-deploy-001`，小写连字符
- `snapshot`: 固定为 `"ubuntu"`
- `config`: 按顺序执行的步骤列表
  - `execute` + `until`: 安装命令，未达条件自动重试最多5次，失败抛异常
  - `execute`（无 until）: launch 命令，后台运行不等待
  - `sleep`: 等待应用启动，轻量应用 10s，重型应用 20s
- `evaluator.result.command`: `which <app> && pgrep -f <app>`，两步验证

## 启动命令注意事项

- 必须加 `DISPLAY=:0`，必须 `&` 后台运行
- Docker 内 Mozilla 系需 `--MOZ_DISABLE_CONTENT_SANDBOX`
- Electron 系需 `--no-sandbox`


## 完整示例（Zotero）

```json
{
  "id": "<app>-deploy-001",
  "snapshot": "ubuntu",
  "instruction": "Install and start <App> application",
  "source": "gui_universe_deploy",
  "config": [
    {
      "type": "execute",
      "parameters": {
        "command": ["bash", "-c", "<下载命令>"]
      }
    },
    {
      "type": "execute",
      "parameters": {
        "command": ["bash", "-c", "<解压/安装命令>"]
      }
    },
    {
      "type": "execute",
      "parameters": {
        "command": ["bash", "-c", "DISPLAY=:0 <启动命令> &"]
      }
    },
    {
      "type": "sleep",
      "parameters": {"seconds": 10}
    }
  ],
  "trajectory": "trajectories/<app>/",
  "related_apps": ["<app>"],
  "evaluator": {
    "func": "check_zotero_running",
    "expected": {},
    "result": {
      "type": "vm_command_line",
      "command": "which <process-name> && pgrep -f <process-name>",
      "shell": true
    }
  },
  "proxy": false,
  "fixed_ip": false,
  "possibility_of_env_change": "low"
}
```

## 字段说明

- `id`: `<app>-deploy-001`，小写连字符
- `snapshot`: 固定为 `"ubuntu"`
- `config`: 按顺序执行的步骤列表
  - `execute`: 执行 bash 命令，command 格式为 `["bash", "-c", "<cmd>"]`
  - `sleep`: 等待秒数，启动后固定 sleep 10
- `evaluator.result.command`: 用 `which <app> && pgrep -f <app>` 两步验证——先确认安装完成，再确认进程运行，避免 snap 安装期间误判

## 启动命令注意事项

- 必须加 `DISPLAY=:0` 环境变量
- 必须以 `&` 后台运行
- Docker 沙箱内需加 `--MOZ_DISABLE_CONTENT_SANDBOX`（Mozilla 系应用）
- Electron 应用需加 `--no-sandbox`
