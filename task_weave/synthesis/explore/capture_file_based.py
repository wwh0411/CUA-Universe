"""Capture helpers for file-based exploration — delegates to app adapter."""

from __future__ import annotations

from pathlib import Path

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.capture import capture_from_vm
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.adapters import get_adapter
from task_weave.synthesis.explore.introspection import default_vm_seed_paths, prepare_seed_on_vm
from task_weave.synthesis.seed_manifest import SeedRecord


def _get_adapter_for_seed(seed: SeedRecord, adapter: AppAdapter | None = None) -> AppAdapter:
    if adapter is not None:
        return adapter
    fmt = seed.format.lower()
    if fmt in ("glb", "blend"):
        return get_adapter("blender")
    elif fmt == "drawio":
        return get_adapter("drawio")
    elif fmt in ("bib", "ris", "pdf"):
        return get_adapter("zotero")
    elif fmt in ("ods", "xlsx", "xls", "csv"):
        return get_adapter("libreoffice_calc")
    elif fmt in ("odt", "odp", "docx", "pptx"):
        return get_adapter("libreoffice")
    elif fmt in ("webm", "mp4", "mov", "mkv"):
        return get_adapter("kdenlive")
    return get_adapter("blender")


def build_app_launch_cmd(seed: SeedRecord, launch_vm_path: str | None = None, adapter: AppAdapter | None = None) -> str:
    """Build launch command using the adapter."""
    a = _get_adapter_for_seed(seed, adapter)
    vm_paths = a.get_vm_paths(seed)
    if launch_vm_path:
        vm_paths["launch_vm_path"] = launch_vm_path
    return a.build_launch_cmd(seed, vm_paths)


# Backwards-compatible alias
def build_blender_launch_cmd(seed: SeedRecord, launch_vm_path: str | None = None) -> str:
    """Legacy alias — delegates to build_app_launch_cmd."""
    return build_app_launch_cmd(seed, launch_vm_path)


def _ensure_exploration_cli(vm: VMHandle, adapter: AppAdapter) -> None:
    """Install app CLI helpers needed by exploration/tool discovery in the VM."""
    if adapter.name == "audacity":
        tarball = Path(__file__).resolve().parent.parent.parent / "cache" / "cli-anything-audacity-live.tar.gz"
        cli_bin = "/home/user/.local/bin/cli-anything-audacity-live"
        if not tarball.exists():
            return
        vm_tar = "/tmp/cli-anything-audacity-live.tar.gz"
        vm_dir = "/home/user/CLI-Anything/audacity-live"
        if not vm.upload_file(str(tarball), vm_tar):
            return
        install_cmd = (
            f"test -x {cli_bin} && {cli_bin} --help >/dev/null 2>&1 && echo SKIP || ("
            f"rm -rf {vm_dir} && mkdir -p {vm_dir} && tar xzf {vm_tar} -C {vm_dir} && "
            f"python3 -m pip install --user --force-reinstall --no-cache-dir {vm_dir} "
            f">/tmp/audacity_cli_install.log 2>&1); "
            f"sudo ln -sf {cli_bin} /usr/local/bin/cli-anything-audacity-live 2>/dev/null || true"
        )
        old_timeout = vm.timeout
        vm.timeout = max(vm.timeout, 120)
        try:
            vm.shell(install_cmd, wait=0.5)
        finally:
            vm.timeout = old_timeout
        return

    if adapter.name == "gimp":
        # Exploration is GUI/screenshot-driven, while synthesis receives the
        # formal GIMP CLI registry from the adapter. Installing the harness
        # inside every short-lived explore VM can disrupt the VM server because
        # it force-reinstalls Python imaging dependencies. Rollout setup still
        # installs the CLI before execution, where it is actually needed.
        return

    if adapter.name == "kdenlive":
        tarball = Path(__file__).resolve().parent.parent.parent / "cache" / "cli-anything-kdenlive.tar.gz"
        cli_bin = "/home/user/.local/bin/cli-anything-kdenlive"
        if not tarball.exists():
            return
        vm_tar = "/tmp/cli-anything-kdenlive.tar.gz"
        vm_dir = "/home/user/CLI-Anything/kdenlive/agent-harness"
        if not vm.upload_file(str(tarball), vm_tar):
            return
        install_cmd = (
            f"test -x {cli_bin} && {cli_bin} --help >/dev/null 2>&1 && echo SKIP || ("
            f"rm -rf {vm_dir} && mkdir -p {vm_dir} && tar xzf {vm_tar} -C {vm_dir} && "
            f"python3 -m pip install --user --force-reinstall --no-cache-dir {vm_dir} "
            f">/tmp/kdenlive_cli_install.log 2>&1)"
        )
        old_timeout = vm.timeout
        vm.timeout = max(vm.timeout, 120)
        try:
            vm.shell(install_cmd, wait=0.5)
        finally:
            vm.timeout = old_timeout
        return

    if adapter.name != "libreoffice" and not adapter.name.startswith("libreoffice_"):
        return

    cli_bin = "cli-anything-libreoffice"
    import_check = (
        "python3 -c \"import inspect, cli_anything.libreoffice.core.document as d; "
        "src=inspect.getsource(d.open_document); assert 'is_odf_path' in src\""
    )

    tarball = Path(__file__).resolve().parent.parent.parent / "cache" / "cli-anything-libreoffice.tar.gz"
    if not tarball.exists():
        return

    vm_tar_path = "/tmp/cli-anything-libreoffice.tar.gz"
    vm_install_dir = "/home/user/CLI-Anything/libreoffice/agent-harness"
    if not vm.upload_file(str(tarball), vm_tar_path):
        return

    install_cmd = (
        f"rm -rf {vm_install_dir} && "
        f"mkdir -p {vm_install_dir} && "
        f"tar xzf {vm_tar_path} -C {vm_install_dir} && "
        f"python3 -m pip install --user --force-reinstall --no-cache-dir {vm_install_dir} >/tmp/libreoffice_cli_install.log 2>&1 && "
        f"chmod +x /home/user/.local/bin/{cli_bin} 2>/dev/null || true; "
        f"sudo ln -sf /home/user/.local/bin/{cli_bin} /usr/local/bin/{cli_bin} 2>/dev/null || true; "
        f"command -v {cli_bin} >/dev/null && {import_check}"
    )
    old_timeout = vm.timeout
    vm.timeout = max(vm.timeout, 120)
    try:
        vm.shell(install_cmd, wait=0.5)
    finally:
        vm.timeout = old_timeout


def capture_seed_exploration(
    vm_ip: str,
    server_port: int,
    seed: SeedRecord,
    n: int,
    model_name: str,
    base_url: str | None,
    api_key: str | None,
    save_dir: str | None = None,
    focus_hint: str | None = None,
    app_description: str | None = None,
    adapter: AppAdapter | None = None,
):
    a = _get_adapter_for_seed(seed, adapter)
    vm = VMHandle(vm_ip, server_port)
    vm_paths_hint = a.get_vm_paths(seed)

    # Kill existing app + clean old files
    vm.shell(
        (
            f"{a.build_kill_cmd()}; "
            f"rm -f '{vm_paths_hint['source_vm_path']}' '{vm_paths_hint.get('prepared_blend_vm_path', '')}' || true"
        ),
        wait=1.0,
    )

    _ensure_exploration_cli(vm, a)
    vm_paths = prepare_seed_on_vm(vm, seed, adapter=a)
    seed_hint = a.build_exploration_hint(seed, vm_paths)
    merged_focus = f"{seed_hint}\n{focus_hint}".strip() if focus_hint else seed_hint

    resolved_app_description = app_description or a.get_app_description()
    post_launch_cmds = a.get_post_launch_commands(seed, vm_paths) if hasattr(a, "get_post_launch_commands") else []

    return capture_from_vm(
        vm_ip=vm_ip,
        server_port=server_port,
        n=n,
        save_dir=save_dir,
        explore=True,
        app_description=resolved_app_description,
        model_name=model_name,
        base_url=base_url,
        api_key=api_key,
        focus_hint=merged_focus,
        app_launch_cmd=a.build_launch_cmd(seed, vm_paths),
        app_launch_wait=a.get_app_launch_wait(),
        post_launch_cmds=post_launch_cmds,
    )
