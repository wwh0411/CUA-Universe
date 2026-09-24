"""Adapter registry — maps app names to AppAdapter instances."""

from __future__ import annotations

from task_weave.synthesis.adapters.base import AppAdapter

_REGISTRY: dict[str, type[AppAdapter]] = {}


def register_adapter(cls: type[AppAdapter]) -> type[AppAdapter]:
    """Class decorator to register an adapter."""
    _REGISTRY[cls.name] = cls
    return cls


def get_adapter(name: str) -> AppAdapter:
    """Get an adapter instance by app name."""
    if name not in _REGISTRY:
        # Lazy imports to populate registry
        _ensure_loaded()
    if name not in _REGISTRY:
        available = ", ".join(sorted(_REGISTRY.keys())) or "(none)"
        raise ValueError(f"Unknown app adapter: {name!r}. Available: {available}")
    return _REGISTRY[name]()


def list_adapters() -> list[str]:
    """List all registered adapter names."""
    _ensure_loaded()
    return sorted(_REGISTRY.keys())


def _ensure_loaded():
    """Import adapter modules to trigger registration."""
    from task_weave.synthesis.adapters import audacity as _audacity  # noqa: F401
    from task_weave.synthesis.adapters import blender as _blender  # noqa: F401
    from task_weave.synthesis.adapters import browser as _browser  # noqa: F401
    from task_weave.synthesis.adapters import drawio as _drawio  # noqa: F401
    from task_weave.synthesis.adapters import gimp as _gimp  # noqa: F401
    from task_weave.synthesis.adapters import godot as _godot  # noqa: F401
    from task_weave.synthesis.adapters import kdenlive as _kdenlive  # noqa: F401
    from task_weave.synthesis.adapters import libreoffice as _libreoffice  # noqa: F401
    from task_weave.synthesis.adapters import libreoffice_calc as _libreoffice_calc  # noqa: F401
    from task_weave.synthesis.adapters import libreoffice_impress as _libreoffice_impress  # noqa: F401
    from task_weave.synthesis.adapters import obs_studio as _obs_studio  # noqa: F401
    from task_weave.synthesis.adapters import qgis as _qgis  # noqa: F401
    from task_weave.synthesis.adapters import thunderbird as _thunderbird  # noqa: F401
    from task_weave.synthesis.adapters import vlc as _vlc  # noqa: F401
    from task_weave.synthesis.adapters import vscode as _vscode  # noqa: F401
    from task_weave.synthesis.adapters import zotero as _zotero  # noqa: F401
