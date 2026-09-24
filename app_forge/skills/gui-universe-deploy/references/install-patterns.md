# Linux 应用安装模式速查

## until 机制（所有模式都应使用）

`_execute_setup` 支持 `until` 参数，安装/启动命令没达到条件会自动重试（最多5次），失败则抛异常让 agent 感知：

```json
{
  "type": "execute",
  "parameters": {
    "command": ["bash", "-c", "<安装命令> && echo 'INSTALL_OK'"],
    "shell": true,
    "until": {"stdout": "INSTALL_OK", "returncode": 0}
  }
}
```

启动验证也可用 until 轮询进程：
```json
{
  "type": "execute",
  "parameters": {
    "command": ["bash", "-c", "which <app> && pgrep -f <app> && echo 'RUNNING'"],
    "shell": true,
    "until": {"stdout": "RUNNING"}
  }
}
```

**优势：** 不再靠 sleep + 事后 pgrep，安装失败直接抛异常，agent 立即感知

---

## 模式 1: tar.xz 二进制包（如 Zotero、Blender）

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "cd /home/user && wget -q '<download-url>' -O app.tar.xz && echo 'DOWNLOAD_OK'"],
    "shell": true, "until": {"stdout": "DOWNLOAD_OK"}}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "cd /home/user && tar -xJf app.tar.xz && echo 'EXTRACT_OK'"],
    "shell": true, "until": {"stdout": "EXTRACT_OK"}}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 /home/user/<AppDir>/<binary> <flags> &"]}},
  {"type": "sleep", "parameters": {"seconds": 10}}
]
```

**解压参数**: `-xJf`（xz），`-xjf`（bz2），`-xzf`（gz）

---

## 模式 2: pip 安装（如 JupyterLab）

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "pip install jupyterlab -i https://pypi.tuna.tsinghua.edu.cn/simple --no-cache-dir -q && echo 'INSTALL_OK'"],
    "shell": true, "until": {"stdout": "INSTALL_OK"}}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 /home/user/.local/bin/jupyter lab --no-browser --ip=127.0.0.1 --port=8888 --ServerApp.token='<JUPYTER_TOKEN>' > /tmp/jupyter.log 2>&1 &"]}},
  {"type": "sleep", "parameters": {"seconds": 20}}
]
```

**VM 用户**: pip 安装到 `/home/user/.local/bin/`，不是 `/root/.local/bin/`

---

## 模式 3: AppImage

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "cd /home/user && wget -q '<url>' -O app.AppImage && chmod +x app.AppImage && echo 'READY'"],
    "shell": true, "until": {"stdout": "READY"}}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 /home/user/app.AppImage --no-sandbox &"]}},
  {"type": "sleep", "parameters": {"seconds": 15}}
]
```

**注意**: Docker 内必须 `--no-sandbox`

---

## 模式 4: deb 包

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "cd /home/user && wget -q -U 'Mozilla/5.0' '<url>' -O app.deb && echo 'DOWNLOAD_OK'"],
    "shell": true, "until": {"stdout": "DOWNLOAD_OK"}}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "echo '<VM_PASSWORD>' | sudo -S dpkg -i /home/user/app.deb 2>&1; echo '<VM_PASSWORD>' | sudo -S apt-get install -f -y && echo 'INSTALL_OK'"],
    "shell": true, "until": {"stdout": "INSTALL_OK"}}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 <binary> > /tmp/<app>.log 2>&1 &"]}},
  {"type": "sleep", "parameters": {"seconds": 20}}
]
```

---

## 模式 5: snap 安装

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "echo '<VM_PASSWORD>' | sudo -S snap install <package> && echo 'INSTALL_OK'"],
    "shell": true, "until": {"stdout": "INSTALL_OK"}}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 <binary> > /tmp/<app>.log 2>&1 &"]}},
  {"type": "sleep", "parameters": {"seconds": 20}}
]
```

**⚠️ snap 120s 超时**：若 `until` 重试5次仍失败，setup 抛异常 → 改用 apt 重试

**进程名**: 安装后在 PATH 可直接调用。验证用 `which <app> && pgrep -f <app>`

---

## 模式 6: apt 安装

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "echo '<VM_PASSWORD>' | sudo -S apt-get install -y <package> && echo 'INSTALL_OK'"],
    "shell": true, "until": {"stdout": "INSTALL_OK"}}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 <binary> > /tmp/<app>.log 2>&1 &"]}},
  {"type": "sleep", "parameters": {"seconds": 10}}
]
```

---

## 常见踩坑

| 问题 | 解决方案 |
|------|----------|
| snap 120s 超时 | until 失败后改用 apt |
| tar 解压失败 | 确认格式：`file app.tar.xz`，选对参数 |
| 启动后进程不存在 | 加 `--no-sandbox` 或 `--MOZ_DISABLE_CONTENT_SANDBOX` |
| wget 下载失败 | 加 `-U "Mozilla/5.0"` |
| pip 安装后命令找不到 | 用绝对路径 `/home/user/.local/bin/<app>` |
| dpkg 报 "Errors were encountered" | 跟一步 `apt-get install -f -y` |
| pgrep 误匹配安装器 | 先 `which <app>` 确认安装完成再 pgrep |

## 模式 1: tar.xz 二进制包（如 Zotero、Blender）

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "cd /home/user && wget -q '<download-url>' -O app.tar.xz"]}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "cd /home/user && tar -xJf app.tar.xz"]}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 /home/user/<AppDir>/<binary> <flags> &"]}},
  {"type": "sleep", "parameters": {"seconds": 10}}
]
```

**适用**: 官网提供 Linux x86_64 tar.xz 下载的应用
**解压参数**: `-xJf`（大写J = xz格式），`-xjf`（小写j = bz2格式），`-xzf`（gz格式）
**进程名**: 通常是二进制文件名，用 `ls <AppDir>/` 确认

---

## 模式 2: pip 安装（如 JupyterLab）

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "pip install jupyterlab -i https://pypi.tuna.tsinghua.edu.cn/simple --no-cache-dir -q && echo 'INSTALL_OK'"]}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 /home/user/.local/bin/jupyter lab --no-browser --ip=127.0.0.1 --port=8888 --ServerApp.token='<JUPYTER_TOKEN>' > /tmp/jupyter.log 2>&1 &"]}},
  {"type": "sleep", "parameters": {"seconds": 20}}
]
```

**适用**: Python 应用，PyPI 上有发布
**进程名**: `pgrep -af 'jupyter'`（注意：pgrep 用 ERE，OR 用 `|` 不是 `\|`）
**VM 用户**: OSWorld VM 里用户是 `user`，pip 安装到 `/home/user/.local/bin/`，不是 `/root/.local/bin/`

---

## 模式 3: AppImage（如部分 Electron 应用）

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "cd /home/user && wget -q '<url>' -O app.AppImage && chmod +x app.AppImage"]}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 /home/user/app.AppImage --no-sandbox &"]}},
  {"type": "sleep", "parameters": {"seconds": 15}}
]
```

**适用**: 提供 AppImage 格式的应用
**注意**: 必须 `chmod +x`，Docker 内需 `--no-sandbox`

---

## 模式 4: deb 包安装（如 Zoom、Slack、Chrome）

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "cd /home/user && wget -q -U 'Mozilla/5.0' '<url>' -O app.deb && echo 'DOWNLOAD_OK'"]}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "echo '<VM_PASSWORD>' | sudo -S dpkg -i /home/user/app.deb 2>&1 | tail -3 && echo 'INSTALL_OK'"]}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "echo '<VM_PASSWORD>' | sudo -S apt-get install -f -y 2>&1 | tail -3 && echo 'DEPS_OK'"]}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 <binary> > /tmp/<app>.log 2>&1 &"]}},
  {"type": "sleep", "parameters": {"seconds": 20}}
]
```

**适用**: 官网提供 .deb 包的应用（Zoom、Slack、Chrome 等）
**关键**: VM sudo 密码由调用者注入 `<VM_PASSWORD>`，不要把真实密码写入 JSON 或仓库。
**依赖修复**: dpkg 报错后必须跟一步 `apt-get install -f -y` 修复缺失依赖
**二进制位置**: deb 安装后通常在 `/opt/<app>/` 或 `/usr/bin/<app>`

## 模式 5: snap 安装（如 Draw.io、多数 Electron 应用）

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "echo '<VM_PASSWORD>' | sudo -S snap install <package> && echo 'INSTALL_OK'"]}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 <binary> > /tmp/<app>.log 2>&1 &"]}},
  {"type": "sleep", "parameters": {"seconds": 20}}
]
```

**适用**: Snap Store 上有的应用，尤其是 Electron 类桌面应用
**优势**: 比 wget 下载 deb/AppImage 快得多，走 Snap CDN 不受 GitHub 120s 超时限制
**二进制位置**: 安装后通常直接在 PATH 里，`snap install drawio` → `drawio` 命令可用
**进程名**: 安装后通常在 PATH 里可直接调用。验证用 `which <app> && pgrep -f <app>`（先确认安装完成，避免匹配到 snap 安装器进程）

## 模式 6: apt 安装（如系统工具）

```json
[
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "echo '<VM_PASSWORD>' | sudo -S apt-get install -y <package>"]}},
  {"type": "execute", "parameters": {"command": ["bash", "-c",
    "DISPLAY=:0 <binary> &"]}},
  {"type": "sleep", "parameters": {"seconds": 10}}
]
```

**适用**: Ubuntu 官方仓库有的应用
**注意**: 同样需要用调用者提供的 `<VM_PASSWORD>` 获取 root 权限。

---

## 常见踩坑

| 问题 | 解决方案 |
|------|----------|
| tar 解压失败 | 确认压缩格式：`file app.tar.xz`，选对参数 |
| 启动后进程不存在 | 加 `--no-sandbox` 或 `--MOZ_DISABLE_CONTENT_SANDBOX` |
| DISPLAY 错误 | 确认用 `DISPLAY=:0`，不是 `:1` |
| wget 下载失败 | 检查 URL 是否需要 User-Agent：加 `-U "Mozilla/5.0"` |
| sleep 不够 | 重型应用（Blender）改为 sleep 20 |
| pip hash 校验失败 / timeout | 改用清华镜像：`pip install <pkg> -i https://pypi.tuna.tsinghua.edu.cn/simple --no-cache-dir` |
| pip 安装后 jupyter command not found | VM 用户是 `user`，用绝对路径：`/home/user/.local/bin/jupyter lab` |
| GitHub releases 下载超时 | OSWorld server 硬限制 120s，125MB 文件根本下不完。优先用 `snap install` 或 `apt`，实在没有才用 wget |
| wget 下载了损坏文件再 dpkg | 超时后文件不完整，dpkg 报 `dpkg-deb --control subprocess returned error exit status 2` |
| dpkg 报 "Errors were encountered" | 缺依赖，跟一步 `echo '<VM_PASSWORD>' \| sudo -S apt-get install -f -y` |
| pgrep 找不到进程 | pgrep 用 POSIX ERE，OR 用 `\|` 不对，应用 `pgrep -af 'jupyter_server\|jupyter lab'` → 改为 `pgrep -af 'jupyter'` |
