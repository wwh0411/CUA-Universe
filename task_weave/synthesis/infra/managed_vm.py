"""Managed single-VM lifecycle for the file-based pipeline."""

from __future__ import annotations

import atexit
import os
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import docker
from loguru import logger

from task_weave.synthesis.capture import _allocate_ports, _remove_container, _start_container, _wait_vm_ready


_VM_START_LOCK = threading.Lock()


def _mount_sources(container: Any) -> list[str]:
    mounts = getattr(container, "attrs", {}).get("Mounts", []) or []
    sources: list[str] = []
    for mount in mounts:
        source = mount.get("Source")
        if source:
            sources.append(os.path.abspath(str(source)))
    return sources


def _mounts(container: Any) -> list[dict[str, Any]]:
    return getattr(container, "attrs", {}).get("Mounts", []) or []


def stop_conflicting_osworld_containers(qcow2_path: str, *, include_exited: bool = True) -> list[str]:
    """Stop/remove OSWorld Docker containers that mount the same qcow2 path.

    This prevents `rw /boot.qcow2` DockerProvider containers from holding a write
    lock while the file-based pipeline tries to start a managed VM.
    """
    target = os.path.abspath(qcow2_path)
    client = docker.from_env()
    removed: list[str] = []
    for container in client.containers.list(all=include_exited):
        try:
            image_tags = (container.image.tags or []) if getattr(container, "image", None) else []
            mounts = _mounts(container)
            matching_mounts = [m for m in mounts if os.path.abspath(str(m.get("Source", ""))) == target]
            if not matching_mounts:
                continue

            # Only remove containers that hold the qcow2 as a writable boot disk.
            # Parallel file-based validation VMs mount the image read-only at
            # /System.qcow2 and must be allowed to coexist.
            holds_write_lock = False
            for mount in matching_mounts:
                destination = str(mount.get("Destination", ""))
                rw = bool(mount.get("RW", False))
                mode = str(mount.get("Mode", "") or "")
                if destination == "/boot.qcow2" or rw or mode == "rw":
                    holds_write_lock = True
                    break

            is_osworld = any("osworld-docker" in tag for tag in image_tags) or container.name.startswith("file_based_")
            if not (holds_write_lock and is_osworld):
                continue
            logger.info(f"[managed_vm] removing conflicting container '{container.name}'")
            container.remove(force=True)
            removed.append(container.name)
        except Exception as exc:
            logger.warning(f"[managed_vm] failed to remove conflicting container '{container.name}': {exc}")
    return removed


@dataclass
class ManagedDockerVM:
    qcow2_path: str
    name: str
    server_port: int
    vnc_port: int
    chromium_port: int
    web_port: int
    container: Any | None = None
    _atexit_registered: bool = False

    @property
    def host(self) -> str:
        return "localhost"

    def start(self, *, timeout: int = 420) -> "ManagedDockerVM":
        stop_conflicting_osworld_containers(self.qcow2_path)
        self.container = _start_container(
            self.qcow2_path,
            self.name,
            self.server_port,
            self.vnc_port,
            self.chromium_port,
            self.web_port,
        )
        if not _wait_vm_ready(self.server_port, timeout):
            try:
                if self.container is not None:
                    logs = self.container.logs(tail=120).decode("utf-8", errors="replace")
                    logger.error(f"[managed_vm] VM failed to become ready. Logs for {self.name}:\n{logs}")
            except Exception:
                pass
            self.stop()
            raise RuntimeError(f"Managed VM {self.name} failed to become ready on port {self.server_port}")
        if not self._atexit_registered:
            atexit.register(self.stop)
            self._atexit_registered = True
        logger.info(
            f"[managed_vm] ready name={self.name} server={self.server_port} vnc={self.vnc_port} chrome={self.chromium_port}"
        )
        return self

    def stop(self) -> None:
        if self._atexit_registered:
            try:
                atexit.unregister(self.stop)
            except Exception:
                pass
            self._atexit_registered = False
        if self.container is not None:
            _remove_container(self.container)
            self.container = None


def start_managed_vm(qcow2_path: str, *, name_prefix: str = "file_based_managed_vm") -> ManagedDockerVM:
    with _VM_START_LOCK:
        server_port = _allocate_ports(5000, 1)[0]
        vnc_port = _allocate_ports(8006, 1)[0]
        chromium_port = _allocate_ports(9222, 1)[0]
        web_port = _allocate_ports(8080, 1)[0]
        unique_suffix = uuid.uuid4().hex[:8]
        vm = ManagedDockerVM(
            qcow2_path=os.path.abspath(qcow2_path),
            name=f"{name_prefix}_{Path(qcow2_path).stem}_{server_port}_{unique_suffix}",
            server_port=server_port,
            vnc_port=vnc_port,
            chromium_port=chromium_port,
            web_port=web_port,
        )
        return vm.start()
