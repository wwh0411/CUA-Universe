import logging
import os
import platform
import shlex
import shutil
import socket
import subprocess
import time
from contextlib import nullcontext
import docker
import psutil
import requests
from filelock import FileLock
from pathlib import Path

from desktop_env.providers.base import Provider

logger = logging.getLogger("desktopenv.providers.docker.DockerProvider")
logger.setLevel(logging.INFO)

WAIT_TIME = 3
RETRY_INTERVAL = 1
LOCK_TIMEOUT = 900


class PortAllocationError(Exception):
    pass


class DockerProvider(Provider):
    def __init__(self, region: str):
        api_timeout = float(os.getenv("OSWORLD_DOCKER_API_TIMEOUT", "60"))
        self.client = docker.from_env(timeout=api_timeout)
        logger.info("Docker API timeout configured to %.1fs", api_timeout)
        self.server_port = None
        self.vnc_port = None
        self.chromium_port = None
        self.vlc_port = None
        self.container = None
        self._vm_copy_path = None
        self._vm_backing_path = None
        self._guest_server_hardened = False
        self.environment = {"DISK_SIZE": "32G", "RAM_SIZE": "4G", "CPU_CORES": "4"}  # Modify if needed
        network_mode = os.getenv("OSWORLD_QEMU_NETWORK_MODE", "tap").strip().lower()
        if network_mode == "user":
            # QEMU's user-mode host forwarding avoids the container-local TAP
            # bridge and iptables DNAT path used by the stock image. Keep 8006
            # on nginx/noVNC; forward only the guest control and app ports.
            self.environment["NETWORK"] = "user"
            self.environment["USER_PORTS"] = "5000,9222,8080"
            logger.info("Using QEMU user networking for guest control ports")
        elif network_mode != "tap":
            raise ValueError(f"Unsupported OSWORLD_QEMU_NETWORK_MODE: {network_mode}")
        proxy = os.getenv("CONTAINER_HTTP_PROXY")
        if proxy:
            self.environment["http_proxy"] = proxy
            self.environment["https_proxy"] = proxy
            self.environment["HTTP_PROXY"] = proxy
            self.environment["HTTPS_PROXY"] = proxy
            logger.info(f"Container proxy set to: {proxy}")

        temp_dir = Path(os.getenv('TEMP') if platform.system() == 'Windows' else '/tmp')
        # Random host-port mode is safe to run independently.  Honour an
        # explicit lock path so one evaluation does not wait behind unrelated
        # fixed-port container launches on a shared host.
        self.lock_file = Path(os.getenv(
            "OSWORLD_DOCKER_PORT_LOCK_FILE",
            str(temp_dir / "docker_port_allocation.lck"),
        ))
        self.lock_file.parent.mkdir(parents=True, exist_ok=True)

    def _get_used_ports(self):
        """Get all currently used ports (both system and Docker)."""
        # Get system ports
        system_ports = set(conn.laddr.port for conn in psutil.net_connections())
        
        # Get Docker container ports. Use the low-level API because
        # docker.models.containers.list() can race with container removal and
        # raise NotFound while inspecting a just-deleted container.
        docker_ports = set()
        try:
            containers = self.client.api.containers(all=False)
        except Exception as e:
            logger.warning(f"Failed to list Docker containers while allocating ports: {e}")
            containers = []
        for container in containers:
            ports = container.get("Ports") or []
            if ports:
                for port_mapping in ports:
                    public_port = port_mapping.get("PublicPort")
                    if public_port is not None:
                        docker_ports.add(int(public_port))
        
        return system_ports | docker_ports

    def _get_available_port(self, start_port: int) -> int:
        """Find next available port starting from start_port."""
        used_ports = self._get_used_ports()
        port = start_port
        while port < 65354:
            if port not in used_ports and self._can_bind_port(port):
                return port
            port += 1
        raise PortAllocationError(f"No available ports found starting from {start_port}")

    def _can_bind_port(self, port: int) -> bool:
        """Return whether a host TCP port can currently be bound by Docker."""
        for host in ("0.0.0.0", "127.0.0.1"):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((host, port))
            except OSError:
                return False
            finally:
                sock.close()
        return True

    @staticmethod
    def _is_truthy_env(name: str) -> bool:
        return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}

    def _wait_for_host_capacity(self):
        """Optionally wait for sufficient host CPU headroom before booting QEMU.

        A VM can be healthy at boot but lose its guest HTTP control channel when
        a shared host is oversubscribed.  The guard is opt-in so upstream usage
        remains unchanged; evaluation launchers set it on shared servers.
        """
        max_load_per_core = float(os.getenv("OSWORLD_MAX_HOST_LOAD_PER_CORE", "0"))
        if max_load_per_core <= 0:
            return

        cores = os.cpu_count() or 1
        max_load = max_load_per_core * cores
        timeout = float(os.getenv("OSWORLD_HOST_CAPACITY_WAIT_TIMEOUT", "0"))
        interval = max(1.0, float(os.getenv("OSWORLD_HOST_CAPACITY_POLL_INTERVAL", "30")))
        deadline = time.time() + timeout if timeout > 0 else None

        while True:
            load = os.getloadavg()[0]
            if load <= max_load:
                logger.info("Host capacity available: load %.1f / %.1f", load, max_load)
                return
            if deadline is not None and time.time() >= deadline:
                raise RuntimeError(
                    f"Host load {load:.1f} exceeds configured limit {max_load:.1f} after waiting {timeout:.0f}s"
                )
            logger.info("Waiting for host capacity: load %.1f exceeds limit %.1f", load, max_load)
            time.sleep(interval)

    def _read_assigned_ports(self):
        """Read Docker-assigned random host ports after container startup."""
        self.container.reload()
        port_map = (self.container.attrs.get("NetworkSettings") or {}).get("Ports") or {}

        def assigned(container_port: int) -> int:
            entries = port_map.get(f"{container_port}/tcp") or []
            if not entries:
                raise PortAllocationError(f"Docker did not assign host port for {container_port}/tcp")
            return int(entries[0]["HostPort"])

        self.vnc_port = assigned(8006)
        self.server_port = assigned(5000)
        self.chromium_port = assigned(9222)
        self.vlc_port = assigned(8080)

    def _wait_for_vm_ready(self, timeout: int = 900):
        """Wait for VM to be ready by checking screenshot endpoint."""
        start_time = time.time()
        
        def check_endpoint(path: str) -> bool:
            try:
                response = requests.get(
                    f"http://127.0.0.1:{self.server_port}{path}",
                    timeout=(10, 10)
                )
                return response.status_code == 200 and bool(response.content)
            except Exception:
                return False

        while time.time() - start_time < timeout:
            if check_endpoint("/screenshot"):
                return True
            logger.info("Checking if virtual machine is ready...")
            time.sleep(RETRY_INTERVAL)
        
        raise TimeoutError("VM failed to become ready within timeout period")

    def _prepare_vm_copy(self, path_to_vm: str, run_id: str, task_id: str) -> str:
        """Create a private qcow2 copy so parallel Docker VMs do not share /boot.qcow2."""
        source = Path(os.path.abspath(path_to_vm))
        if not source.exists():
            raise FileNotFoundError(f"VM image not found: {source}")

        copy_root = Path(os.getenv(
            "OSWORLD_VM_COPY_DIR",
            str(Path(tempfile.gettempdir()) / "osworld-vm-copies"),
        ))
        copy_root.mkdir(parents=True, exist_ok=True)
        safe_run = "".join(c if c.isalnum() or c in "_.-" else "-" for c in (run_id or "manual"))[:80]
        safe_task = "".join(c if c.isalnum() or c in "_.-" else "-" for c in (task_id or ""))[:80]
        suffix = f"-{safe_task}" if safe_task else ""
        copy_path = copy_root / f"{source.stem}-{safe_run}{suffix}-{os.getpid()}-{int(time.time() * 1000)}{source.suffix}"
        copy_mode = os.getenv("OSWORLD_VM_COPY_MODE", "copy").strip().lower()
        if copy_mode == "overlay":
            backing_link = copy_root / f"backing-{source.name}"
            if not backing_link.exists():
                backing_link.symlink_to(source)
            logger.info(f"Creating VM overlay for isolated Docker boot: {source} -> {copy_path}")
            backing_name = backing_link.name
            subprocess.run(
                [
                    "qemu-img",
                    "create",
                    "-f",
                    "qcow2",
                    "-F",
                    "qcow2",
                    "-b",
                    backing_name,
                    str(copy_path),
                ],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self._vm_backing_path = str(backing_link)
        else:
            logger.info(f"Copying VM image for isolated Docker boot: {source} -> {copy_path}")
            shutil.copy2(source, copy_path)
            self._vm_backing_path = None
        self._vm_copy_path = str(copy_path)
        return self._vm_copy_path

    def _run_guest_command(self, command: str, timeout: int = 120) -> dict:
        # The guest HTTP server can briefly restart after boot. Retrying here
        # prevents a transient controller reset from invalidating an episode.
        last_error = None
        for attempt in range(4):
            try:
                response = requests.post(
                    f"http://127.0.0.1:{self.server_port}/execute",
                    json={"command": command, "shell": True},
                    timeout=(10, timeout),
                )
                response.raise_for_status()
                return response.json()
            except requests.RequestException as error:
                last_error = error
                if attempt == 3:
                    break
                delay = 2 ** attempt
                logger.warning(
                    "Guest command request failed (attempt %s/4); retrying in %ss: %s",
                    attempt + 1,
                    delay,
                    error,
                )
                time.sleep(delay)
        raise last_error

    def _probe_guest_bash_endpoint(self) -> dict:
        response = requests.post(
            f"http://127.0.0.1:{self.server_port}/run_bash_script",
            json={"script": "echo osworld_cli_probe", "timeout": 5},
            timeout=(10, 15),
        )
        response.raise_for_status()
        return response.json()

    def _ensure_guest_bash_endpoint(self):
        """Patch old guest images whose /run_bash_script references missing _append_event."""
        # /screenshot becomes available before the guest service has completed
        # all route initialization. Do not restart a healthy service merely
        # because the first bash probe races that startup window.
        startup_deadline = time.time() + float(os.getenv("OSWORLD_GUEST_BASH_READY_TIMEOUT", "90"))
        last_error = None
        while time.time() < startup_deadline:
            try:
                probe = self._probe_guest_bash_endpoint()
                if probe.get("status") == "success" and "osworld_cli_probe" in (probe.get("output") or ""):
                    logger.info("Guest /run_bash_script endpoint is ready")
                    return
                last_error = probe
            except Exception as e:
                last_error = e
            time.sleep(RETRY_INTERVAL)
        logger.warning(f"Guest /run_bash_script did not become ready before legacy patch: {last_error}")

        patch_command = r"""python3 - <<'PY'
from pathlib import Path

path = Path("/home/user/server/main.py")
text = path.read_text()
if "def _append_event(" not in text:
    marker = 'recording_path = "/tmp/recording.mp4"\n'
    if marker not in text:
        raise SystemExit("server marker not found")
    text = text.replace(
        marker,
        marker + "\n\ndef _append_event(*args, **kwargs):\n    return None\n",
        1,
    )
    path.write_text(text)
PY
(sleep 1; sudo systemctl restart osworld.service) >/tmp/osworld_service_restart.log 2>&1 &
"""
        result = self._run_guest_command(patch_command, timeout=120)
        if result.get("returncode") != 0:
            raise RuntimeError(f"Failed to patch guest /run_bash_script: {result}")

        deadline = time.time() + 60
        last_error = None
        while time.time() < deadline:
            try:
                probe = self._probe_guest_bash_endpoint()
                if probe.get("status") == "success" and "osworld_cli_probe" in (probe.get("output") or ""):
                    logger.info("Guest /run_bash_script endpoint is healthy after patch")
                    return
                last_error = probe
            except Exception as e:
                last_error = e
            time.sleep(RETRY_INTERVAL)
        raise RuntimeError(f"Guest /run_bash_script did not recover after patch: {last_error}")

    def _harden_guest_http_server(self):
        """Disable Flask's development reloader in the guest control service.

        The reloader can replace the process while an action is in flight, which
        appears to the controller as a transient RemoteDisconnected error. This
        changes only the control-plane server startup, not the evaluated desktop
        or task state.
        """
        if self._guest_server_hardened:
            return

        command = r'''python3 - <<'PY'
from pathlib import Path

path = Path("/home/user/server/main.py")
text = path.read_text()
old = 'app.run(debug=True, host="0.0.0.0")'
new = 'app.run(debug=False, host="0.0.0.0", threaded=True, use_reloader=False)'
if old in text:
    path.write_text(text.replace(old, new, 1))
elif new not in text:
    raise SystemExit("unexpected OSWorld server startup")
PY
(sleep 1; sudo systemctl restart osworld.service) >/tmp/osworld_server_harden.log 2>&1 &
'''
        result = self._run_guest_command(command, timeout=120)
        if result.get("returncode") != 0:
            raise RuntimeError(f"Failed to harden guest OSWorld server: {result}")

        deadline = time.time() + 60
        last_error = None
        while time.time() < deadline:
            try:
                probe = self._probe_guest_bash_endpoint()
                if probe.get("status") == "success" and "osworld_cli_probe" in (probe.get("output") or ""):
                    self._guest_server_hardened = True
                    logger.info("Guest OSWorld server is running without the Flask reloader")
                    return
                last_error = probe
            except Exception as error:
                last_error = error
            time.sleep(RETRY_INTERVAL)
        raise RuntimeError(f"Guest OSWorld server did not recover after hardening: {last_error}")

    def _ensure_guest_office_uno_open(self):
        """Make guest Office setup open documents in a GUI UNO listener."""
        patch_command = r'''python3 - <<'PY'
from pathlib import Path

path = Path("/home/user/server/main.py")
text = path.read_text()
if "OSWORLD_OFFICE_UNO_OPEN" in text:
    raise SystemExit(0)

old = ''' + 'r' + '''"""        if is_file_path:
            # Handle file opening
            if platform.system() == "Windows":
                os.startfile(path_obj)
            else:
                open_cmd: str = "open" if platform.system() == "Darwin" else "xdg-open"
                subprocess.Popen([open_cmd, str(path_obj)])
            file_name = path_obj.name
            file_name_without_ext, _ = os.path.splitext(file_name)
"""''' + r'''
new = ''' + 'r' + '''"""        if is_file_path:
            # OSWORLD_OFFICE_UNO_OPEN: keep GUI and CLI on one LibreOffice process.
            office_suffixes = {".ods", ".xls", ".xlsx", ".xlsm", ".odt", ".doc", ".docx", ".odp", ".ppt", ".pptx"}
            if platform.system() == "Linux" and path_obj.suffix.lower() in office_suffixes:
                subprocess.Popen([
                    "soffice",
                    "--accept=socket,host=localhost,port=2002;urp;StarOffice.ComponentContext",
                    "--norestore",
                    "--nologo",
                    str(path_obj),
                ])
            elif platform.system() == "Windows":
                os.startfile(path_obj)
            else:
                open_cmd: str = "open" if platform.system() == "Darwin" else "xdg-open"
                subprocess.Popen([open_cmd, str(path_obj)])
            file_name = path_obj.name
            file_name_without_ext, _ = os.path.splitext(file_name)
"""''' + r'''
if old not in text:
    raise SystemExit("open_file marker not found")
path.write_text(text.replace(old, new, 1))
PY
(sleep 1; sudo systemctl restart osworld.service) >/tmp/osworld_office_uno_restart.log 2>&1 &
'''
        result = self._run_guest_command(patch_command, timeout=120)
        if result.get("returncode") != 0:
            raise RuntimeError(f"Failed to patch guest Office UNO opener: {result}")

        self._wait_for_vm_ready(timeout=60)
        logger.info("Guest Office opener patched for shared GUI/UNO sessions")

    def _sanitize_guest_proxy_env(self):
        """Remove stale proxy env/config baked into old guest images before task setup."""
        # This changes guest-wide state and restarts the controller, which can
        # interrupt the request executing this method. Keep the official
        # no-proxy setup untouched unless a caller explicitly requests repair
        # of a known stale-proxy image.
        if not self._is_truthy_env("OSWORLD_SANITIZE_GUEST_PROXY"):
            logger.info("Skipping guest proxy sanitization; set OSWORLD_SANITIZE_GUEST_PROXY=1 to opt in")
            return
        client_password = os.getenv("OSWORLD_CLIENT_PASSWORD", "password")
        quoted_password = shlex.quote(client_password)
        command = rf"""cat >/tmp/osworld_clean_proxy.py <<'PY'
from pathlib import Path

proxy_keys = {"http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"}

env_path = Path("/etc/environment")
if env_path.exists():
    lines = env_path.read_text(errors="replace").splitlines()
    kept = [line for line in lines if line.split("=", 1)[0].strip() not in proxy_keys]
    if kept != lines:
        env_path.write_text("\n".join(kept) + ("\n" if kept else ""))

for rc in [
    Path("/home/user/.bashrc"),
    Path("/root/.bashrc"),
    Path("/etc/profile"),
    *Path("/etc/profile.d").glob("*.sh"),
]:
    if rc.exists():
        lines = rc.read_text(errors="replace").splitlines()
        kept = [
            line for line in lines
            if not any(line.strip().startswith(f"export {{key}}=") for key in proxy_keys)
        ]
        if kept != lines:
            rc.write_text("\n".join(kept) + ("\n" if kept else ""))

apt_paths = []
for apt_path in [Path("/etc/apt/apt.conf"), *Path("/etc/apt/apt.conf.d").glob("*")]:
    if apt_path.exists() and apt_path.is_file():
        apt_paths.append(apt_path)

for apt_path in apt_paths:
    lines = apt_path.read_text(errors="replace").splitlines()
    kept = [
        line for line in lines
        if not ("Acquire::" in line and "Proxy" in line)
    ]
    if kept != lines:
        apt_path.write_text("\n".join(kept) + ("\n" if kept else ""))
PY
printf '%s\n' {quoted_password} | sudo -S python3 /tmp/osworld_clean_proxy.py
printf '%s\n' {quoted_password} | sudo -S systemctl stop packagekit.service packagekit-offline-update.service >/dev/null 2>&1 || true
printf '%s\n' {quoted_password} | sudo -S systemctl mask packagekit.service packagekit-offline-update.service >/dev/null 2>&1 || true
printf '%s\n' {quoted_password} | sudo -S pkill -f packagekitd >/dev/null 2>&1 || true
printf '%s\n' {quoted_password} | sudo -S rm -f /var/lib/apt/lists/lock /var/cache/apt/archives/lock >/dev/null 2>&1 || true
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
(sleep 1; printf '%s\n' {quoted_password} | sudo -S systemctl restart osworld.service) >/tmp/osworld_proxy_cleanup_restart.log 2>&1 &
"""
        try:
            result = self._run_guest_command(command, timeout=60)
            if result.get("returncode") != 0:
                logger.warning(f"Guest stale proxy cleanup returned nonzero: {result}")
            else:
                logger.info("Guest stale proxy environment cleaned")
                time.sleep(3)
                self._wait_for_vm_ready(timeout=60)
                self._ensure_guest_bash_endpoint()
        except Exception as e:
            logger.warning(f"Guest stale proxy cleanup failed: {e}")

    def start_emulator(self, path_to_vm: str, headless: bool, os_type: str):
        self._wait_for_host_capacity()
        # Use a single lock for all port allocation and container startup
        use_random_ports = self._is_truthy_env("OSWORLD_DOCKER_RANDOM_PORTS")
        # Docker chooses the published host ports in random-port mode, so no
        # shared port-allocation state exists to protect. Avoid queuing behind
        # unrelated fixed-port VM launches on a shared evaluation host.
        lock = nullcontext() if use_random_ports else FileLock(str(self.lock_file), timeout=LOCK_TIMEOUT)
        
        try:
            with lock:
                # Allocate all required host ports. Defaults preserve upstream behavior;
                # env overrides let concurrent evaluations avoid each other's port ranges.
                if not use_random_ports:
                    self.vnc_port = self._get_available_port(int(os.getenv("OSWORLD_VNC_PORT_BASE", "8006")))
                    self.server_port = self._get_available_port(int(os.getenv("OSWORLD_SERVER_PORT_BASE", "5000")))
                    self.chromium_port = self._get_available_port(int(os.getenv("OSWORLD_CHROMIUM_PORT_BASE", "9222")))
                    self.vlc_port = self._get_available_port(int(os.getenv("OSWORLD_VLC_PORT_BASE", "8080")))

                # Start container while still holding the lock
                # Check if KVM is available
                devices = []
                if os.path.exists("/dev/kvm"):
                    devices.append("/dev/kvm")
                    logger.info("KVM device found, using hardware acceleration")
                else:
                    self.environment["KVM"] = "N"
                    logger.warning("KVM device not found, running without hardware acceleration (will be slower)")

                run_id = os.getenv("OSWORLD_RUN_ID", "")
                task_id = os.getenv("OSWORLD_TASK_ID", "")
                name_prefix = os.getenv("OSWORLD_CONTAINER_NAME_PREFIX", "osworld-eval")
                container_name = None
                if run_id:
                    safe_task = "".join(c if c.isalnum() or c in "_.-" else "-" for c in task_id)[:80]
                    suffix = f"-{safe_task}" if safe_task else ""
                    unique_suffix = f"{os.getpid()}-{int(time.time() * 1000)}"
                    name_stem = "".join(
                        c if c.isalnum() or c in "_.-" else "-"
                        for c in f"{name_prefix}-{run_id}{suffix}"
                    )
                    # Docker caps names at 120 chars in this provider. Preserve the
                    # unique tail; truncating it causes restart-name collisions.
                    container_name = f"{name_stem[:120 - len(unique_suffix) - 1]}-{unique_suffix}"
                labels = {
                    "osworld.managed_by": "osworld-evaluation",
                }
                if run_id:
                    labels["osworld.run_id"] = run_id
                if task_id:
                    labels["osworld.task_id"] = task_id

                vm_path_for_container = self._prepare_vm_copy(path_to_vm, run_id, task_id)

                run_kwargs = {
                    "image": "happysixd/osworld-docker:latest",
                    "environment": self.environment,
                    "cap_add": ["NET_ADMIN"],
                    "devices": devices,
                    "labels": labels,
                    # Keep concurrent OSWorld evaluations bounded by the agreed guest size.
                    "nano_cpus": int(os.getenv("OSWORLD_DOCKER_NANO_CPUS", "4000000000")),
                    # The guest itself receives RAM_SIZE=4G. Reserve a small amount for
                    # QEMU and the container runtime so the guest is not OOM-killed.
                    "mem_limit": os.getenv("OSWORLD_DOCKER_MEM_LIMIT", "4608m"),
                }
                if container_name:
                    run_kwargs["name"] = container_name

                volumes = {
                    vm_path_for_container: {
                        "bind": "/boot.qcow2",
                        "mode": "rw",
                    }
                }
                if self._vm_backing_path:
                    volumes[self._vm_backing_path] = {
                        "bind": f"/{Path(self._vm_backing_path).name}",
                        "mode": "ro",
                    }

                if use_random_ports:
                    ports = {
                        8006: None,
                        5000: None,
                        9222: None,
                        8080: None,
                    }
                else:
                    ports = {
                        8006: self.vnc_port,
                        5000: self.server_port,
                        9222: self.chromium_port,
                        8080: self.vlc_port,
                    }

                self.container = self.client.containers.run(
                    **run_kwargs,
                    volumes=volumes,
                    ports=ports,
                    detach=True
                )
                if use_random_ports:
                    self._read_assigned_ports()

            logger.info(f"Started container with ports - VNC: {self.vnc_port}, "
                       f"Server: {self.server_port}, Chrome: {self.chromium_port}, VLC: {self.vlc_port}")

            # Wait for VM to be ready
            self._wait_for_vm_ready()
            self._ensure_guest_bash_endpoint()
            self._harden_guest_http_server()
            self._sanitize_guest_proxy_env()
            # LibreOffice's shared UNO listener is only needed by the CLI
            # repair path. Restarting the guest service for every app makes
            # concurrent non-Office evaluations lose their control endpoint.
            if os.getenv("OSWORLD_ENABLE_OFFICE_UNO_PATCH", "0") == "1":
                self._ensure_guest_office_uno_open()

        except Exception as e:
            # Clean up if anything goes wrong
            if self.container:
                try:
                    self.container.stop()
                    self.container.remove()
                except:
                    pass
            if self._vm_copy_path:
                try:
                    Path(self._vm_copy_path).unlink(missing_ok=True)
                    logger.info(f"Removed failed VM copy: {self._vm_copy_path}")
                except Exception as cleanup_error:
                    logger.warning(f"Failed to remove VM copy {self._vm_copy_path}: {cleanup_error}")
                finally:
                    self._vm_copy_path = None
                    self._vm_backing_path = None
            raise e

    def get_ip_address(self, path_to_vm: str) -> str:
        if not all([self.server_port, self.chromium_port, self.vnc_port, self.vlc_port]):
            raise RuntimeError("VM not started - ports not allocated")
        # Docker may publish IPv4 and IPv6 on different random host ports.
        # The selected port is the IPv4 binding, so never let `localhost`
        # resolve to ::1 here.
        return f"127.0.0.1:{self.server_port}:{self.chromium_port}:{self.vnc_port}:{self.vlc_port}"

    def save_state(self, path_to_vm: str, snapshot_name: str):
        raise NotImplementedError("Snapshots not available for Docker provider")

    def revert_to_snapshot(self, path_to_vm: str, snapshot_name: str):
        self.stop_emulator(path_to_vm)

    def stop_emulator(self, path_to_vm: str, region=None, *args, **kwargs):
        # Note: region parameter is ignored for Docker provider
        # but kept for interface consistency with other providers
        if self.container:
            logger.info("Stopping VM...")
            try:
                self.container.stop()
                self.container.remove()
                time.sleep(WAIT_TIME)
            except Exception as e:
                logger.error(f"Error stopping container: {e}")
            finally:
                self.container = None
                if self._vm_copy_path:
                    try:
                        Path(self._vm_copy_path).unlink(missing_ok=True)
                        logger.info(f"Removed VM copy: {self._vm_copy_path}")
                    except Exception as cleanup_error:
                        logger.warning(f"Failed to remove VM copy {self._vm_copy_path}: {cleanup_error}")
                    finally:
                        self._vm_copy_path = None
                        self._vm_backing_path = None
                self.server_port = None
                self.vnc_port = None
                self.chromium_port = None
                self.vlc_port = None
