"""Seed manifest helpers for file-based synthesis."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_PROMPT_METADATA_ORDER = [
    "seed_stem",
    "prepared_cli_project_path",
    "required_result_vm_path",
    "forbidden_output_paths",
    "likely_asset_type",
    "one_sentence_caption",
    "visual_description",
    "salient_regions",
    "text_elements",
    "safe_edit_targets",
    "avoid_mentions",
    "document_type",
    "document_title",
    "document_subtitle",
    "content_summary",
    "headings",
    "paragraph_preview",
    "table_previews",
    "editable_anchors",
    "dataset_name",
    "dataset_description",
    "dataset_tags",
    "dataset_categories",
    "dataset_lvis_categories",
    "scene_count",
    "node_count",
    "mesh_count",
    "object_count",
    "mesh_object_count",
    "material_count",
    "texture_count",
    "image_count",
    "collection_count",
    "light_count",
    "camera_count",
    "armature_count",
    "animation_count",
    "accessor_count",
    "extensions_used",
    "object_names",
    "mesh_object_names",
    "material_names",
    "collection_names",
]

_PROMPT_METADATA_SKIP = {
    "metadata_path",
    "dataset_thumbnail_url",
    "introspection_source",
    "format",  # already shown from seed.format
}


@dataclass(slots=True)
class SeedRecord:
    """One seed asset record used by the file-based pipeline."""

    seed_id: str
    local_path: str
    format: str
    file_size: int = 0
    repo_id: str = ""
    repo_path: str = ""
    downloaded: bool = False
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SeedRecord":
        metadata = dict(data.get("metadata") or {})
        reserved = {
            "seed_id",
            "local_path",
            "format",
            "file_size",
            "repo_id",
            "repo_path",
            "downloaded",
            "tags",
            "metadata",
        }
        for key in reserved:
            metadata.pop(key, None)
        for key, value in data.items():
            if key not in reserved:
                metadata.setdefault(key, value)
        return cls(
            seed_id=str(data["seed_id"]),
            local_path=str(data["local_path"]),
            format=str(data.get("format", "")),
            file_size=int(data.get("file_size", 0)),
            repo_id=str(data.get("repo_id", "")),
            repo_path=str(data.get("repo_path", "")),
            downloaded=bool(data.get("downloaded", False)),
            tags=[str(tag) for tag in data.get("tags", [])],
            metadata=metadata,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed_id": self.seed_id,
            "local_path": self.local_path,
            "format": self.format,
            "file_size": self.file_size,
            "repo_id": self.repo_id,
            "repo_path": self.repo_path,
            "downloaded": self.downloaded,
            "tags": list(self.tags),
            **self.metadata,
        }

    def exists(self) -> bool:
        return Path(self.local_path).is_file()

    def to_prompt_block(self) -> str:
        # Show only filename, not full host path (LLM may confuse it with VM path)
        filename = Path(self.local_path).name
        lines = [
            f"seed_id: {self.seed_id}",
            f"seed_filename: {filename}",
            f"format: {self.format}",
            f"file_size: {self.file_size}",
        ]
        if self.repo_id:
            lines.append(f"repo_id: {self.repo_id}")
        if self.repo_path:
            lines.append(f"repo_path: {self.repo_path}")
        if self.tags:
            lines.append(f"tags: {', '.join(self.tags)}")
        if self.metadata:
            for key in _PROMPT_METADATA_ORDER:
                if key not in self.metadata:
                    continue
                value = self.metadata[key]
                if value in ("", [], None):
                    continue
                if isinstance(value, (dict, list)):
                    rendered = json.dumps(value, ensure_ascii=False)
                else:
                    rendered = value
                lines.append(f"{key}: {rendered}")
            for key, value in sorted(self.metadata.items()):
                if key in _PROMPT_METADATA_ORDER or key in _PROMPT_METADATA_SKIP:
                    continue
                if value in ("", [], None):
                    continue
                if isinstance(value, (dict, list)):
                    rendered = json.dumps(value, ensure_ascii=False)
                else:
                    rendered = value
                lines.append(f"{key}: {rendered}")
        return "\n".join(lines)


def load_seed_manifest(path: str | Path) -> list[SeedRecord]:
    manifest_path = Path(path)
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Seed manifest must be a list: {manifest_path}")
    return [SeedRecord.from_dict(item) for item in data]
