from __future__ import annotations

from pathlib import Path
from typing import Any

from cli_anything.zotero.core.catalog import collection_items, get_item, local_api_scope
from cli_anything.zotero.core.discovery import RuntimeContext
from cli_anything.zotero.utils import zotero_http


SUPPORTED_EXPORT_FORMATS = ("ris", "bibtex", "biblatex", "csljson", "csv", "mods", "refer")


def _require_local_api(runtime: RuntimeContext) -> None:
    if not runtime.local_api_available:
        raise RuntimeError(
            "Zotero Local API is not available. Start Zotero and enable "
            "`extensions.zotero.httpServer.localAPI.enabled` first."
        )


def _resolve_item(runtime: RuntimeContext, ref: str | int | None, session: dict[str, Any] | None = None) -> dict[str, Any]:
    item = get_item(runtime, ref, session=session)
    return item


def export_item(
    runtime: RuntimeContext,
    ref: str | int | None,
    fmt: str,
    session: dict[str, Any] | None = None,
    output_path: str | None = None,
) -> dict[str, Any]:
    _require_local_api(runtime)
    if fmt not in SUPPORTED_EXPORT_FORMATS:
        raise RuntimeError(f"Unsupported export format: {fmt}")
    item = _resolve_item(runtime, ref, session=session)
    key = str(item["key"])
    scope = local_api_scope(runtime, int(item["libraryID"]))
    body = zotero_http.local_api_get_text(runtime.environment.port, f"{scope}/items/{key}", params={"format": fmt})
    payload = {"itemKey": key, "libraryID": int(item["libraryID"]), "format": fmt, "content": body}
    if output_path:
        destination = Path(output_path).expanduser()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(body, encoding="utf-8")
        payload["output"] = str(destination)
    return payload


def export_collection(
    runtime: RuntimeContext,
    ref: str | int | None,
    fmt: str,
    output_path: str,
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Export every top-level item in a collection to one text file."""
    _require_local_api(runtime)
    if fmt not in SUPPORTED_EXPORT_FORMATS:
        raise RuntimeError(f"Unsupported export format: {fmt}")
    items = collection_items(runtime, ref, session=session)
    if not items:
        raise RuntimeError("Collection has no items to export")
    contents = [export_item(runtime, item["key"], fmt, session=session)["content"].strip() for item in items]
    destination = Path(output_path).expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n\n".join(part for part in contents if part) + "\n", encoding="utf-8")
    return {
        "collection": str(ref) if ref is not None else None,
        "item_count": len(items),
        "format": fmt,
        "output": str(destination),
    }


def citation_item(
    runtime: RuntimeContext,
    ref: str | int | None,
    *,
    style: str | None = None,
    locale: str | None = None,
    linkwrap: bool = False,
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _require_local_api(runtime)
    item = _resolve_item(runtime, ref, session=session)
    key = str(item["key"])
    params: dict[str, Any] = {"format": "json", "include": "citation"}
    if style:
        params["style"] = style
    if locale:
        params["locale"] = locale
    if linkwrap:
        params["linkwrap"] = "1"
    scope = local_api_scope(runtime, int(item["libraryID"]))
    payload = zotero_http.local_api_get_json(runtime.environment.port, f"{scope}/items/{key}", params=params)
    citation = payload.get("citation") if isinstance(payload, dict) else (payload[0].get("citation") if payload else None)
    return {
        "itemKey": key,
        "libraryID": int(item["libraryID"]),
        "style": style,
        "locale": locale,
        "linkwrap": linkwrap,
        "citation": citation,
    }


def bibliography_item(
    runtime: RuntimeContext,
    ref: str | int | None,
    *,
    style: str | None = None,
    locale: str | None = None,
    linkwrap: bool = False,
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _require_local_api(runtime)
    item = _resolve_item(runtime, ref, session=session)
    key = str(item["key"])
    params: dict[str, Any] = {"format": "json", "include": "bib"}
    if style:
        params["style"] = style
    if locale:
        params["locale"] = locale
    if linkwrap:
        params["linkwrap"] = "1"
    scope = local_api_scope(runtime, int(item["libraryID"]))
    payload = zotero_http.local_api_get_json(runtime.environment.port, f"{scope}/items/{key}", params=params)
    bibliography = payload.get("bib") if isinstance(payload, dict) else (payload[0].get("bib") if payload else None)
    return {
        "itemKey": key,
        "libraryID": int(item["libraryID"]),
        "style": style,
        "locale": locale,
        "linkwrap": linkwrap,
        "bibliography": bibliography,
    }
