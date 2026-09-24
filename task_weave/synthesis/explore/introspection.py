"""Seed introspection and VM setup helpers for file-based tasks."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters import get_adapter
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.seed_manifest import SeedRecord, load_seed_manifest


def _get_adapter_for_seed(seed: SeedRecord, adapter: AppAdapter | None = None) -> AppAdapter:
    """Resolve adapter: use provided one, or infer from seed format."""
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
    return get_adapter("blender")


def default_vm_seed_paths(seed: SeedRecord, adapter: AppAdapter | None = None) -> dict[str, str]:
    return _get_adapter_for_seed(seed, adapter).get_vm_paths(seed)


def build_seed_resource_spec(seed: SeedRecord, adapter: AppAdapter | None = None) -> dict[str, str]:
    return _get_adapter_for_seed(seed, adapter).build_seed_resource_spec(seed)


def build_light_setup_spec(seed: SeedRecord, adapter: AppAdapter | None = None) -> dict[str, Any]:
    return _get_adapter_for_seed(seed, adapter).build_light_setup_spec(seed)


def introspect_seed(seed: SeedRecord, output_dir: str | Path, adapter: AppAdapter | None = None) -> dict[str, Any]:
    return _get_adapter_for_seed(seed, adapter).introspect_seed(seed, Path(output_dir))


def prepare_seed_on_vm(vm: VMHandle, seed: SeedRecord, adapter: AppAdapter | None = None) -> dict[str, str]:
    return _get_adapter_for_seed(seed, adapter).prepare_seed_on_vm(vm, seed)


def enrich_manifest_with_introspection(
    manifest_path: str | Path,
    output_dir: str | Path,
    *,
    limit: int | None = None,
    adapter: AppAdapter | None = None,
) -> list[dict[str, Any]]:
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    seeds = load_seed_manifest(manifest_path)
    selected = seeds if limit is None else seeds[:limit]

    updated_by_id: dict[str, dict[str, Any]] = {}
    for seed in selected:
        meta = introspect_seed(seed, output_dir, adapter=adapter)
        meta["metadata_path"] = str(Path(output_dir) / f"{seed.seed_id}.json")
        record = seed.to_dict()
        record.update(meta)
        updated_by_id[seed.seed_id] = record

    updated_manifest: list[dict[str, Any]] = []
    for entry in manifest:
        seed_id = entry.get("seed_id")
        updated_manifest.append(updated_by_id.get(seed_id, entry))

    manifest_path.write_text(json.dumps(updated_manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return updated_manifest


def enrich_manifest_with_objaverse_metadata(
    manifest_path: str | Path,
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    seeds = load_seed_manifest(manifest_path)
    selected = seeds if limit is None else seeds[:limit]
    updates = _load_minimal_objaverse_metadata(selected)

    updated_manifest: list[dict[str, Any]] = []
    for entry in manifest:
        seed_id = entry.get("seed_id")
        extra = updates.get(seed_id)
        if extra is None:
            updated_manifest.append(entry)
            continue
        merged = dict(entry)
        for key, value in extra.items():
            if value in ("", [], None):
                continue
            merged[key] = value
        updated_manifest.append(merged)

    manifest_path.write_text(json.dumps(updated_manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return updated_manifest


def _clean_objaverse_text(text: str, *, max_len: int = 400) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", text or "")
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[*_#`>-]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:max_len].strip()


def _load_minimal_objaverse_metadata(seeds: list[SeedRecord]) -> dict[str, dict[str, Any]]:
    """Load optional Objaverse annotations for GLB seed manifests."""
    try:
        import objaverse
    except ImportError as exc:
        raise RuntimeError("Install the optional 'objaverse' package to enrich Objaverse seeds") from exc

    uids = [Path(seed.repo_path).stem for seed in seeds]
    annotations = objaverse.load_annotations(uids)
    lvis_by_uid: dict[str, list[str]] = {uid: [] for uid in uids}
    for category, members in objaverse.load_lvis_annotations().items():
        if isinstance(category, str) and isinstance(members, list):
            for uid in members:
                if uid in lvis_by_uid and len(lvis_by_uid[uid]) < 10:
                    lvis_by_uid[uid].append(category)

    enriched: dict[str, dict[str, Any]] = {}
    for uid, seed in zip(uids, seeds):
        annotation = annotations.get(uid) or {}
        images = ((annotation.get("thumbnails") or {}).get("images") or [])
        thumbnail = max(
            (image for image in images if isinstance(image, dict)),
            key=lambda image: image.get("width", 0),
            default={},
        )
        enriched[seed.seed_id] = {
            "dataset_name": str(annotation.get("name") or "").strip(),
            "dataset_description": _clean_objaverse_text(str(annotation.get("description") or "")),
            "dataset_tags": [str(tag.get("name") or "").strip() for tag in (annotation.get("tags") or [])[:10] if isinstance(tag, dict) and tag.get("name")],
            "dataset_categories": [str(category.get("name") or "").strip() for category in (annotation.get("categories") or [])[:10] if isinstance(category, dict) and category.get("name")],
            "dataset_lvis_categories": lvis_by_uid[uid],
            "dataset_thumbnail_url": str(thumbnail.get("url") or ""),
        }
    return enriched


def build_prepare_glb_shell(vm_source_path: str, vm_blend_path: str) -> str:
    """Backwards-compatible wrapper — delegates to BlenderAdapter."""
    from task_weave.synthesis.adapters.blender import _build_prepare_glb_shell
    return _build_prepare_glb_shell(vm_source_path, vm_blend_path)
