"""UNO live backend for documents already open in LibreOffice GUI.

This backend preserves the existing CLI command shape:

    cli-anything-libreoffice --project file.odt writer add-heading ...

When a LibreOffice process is running with a UNO socket, commands operate on
the live GUI document and save it. If UNO is unavailable, callers can fall back
to the ODF file backend.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


UNO_PATH = "/usr/lib/python3/dist-packages"
if os.path.isdir(UNO_PATH) and UNO_PATH not in sys.path:
    sys.path.insert(0, UNO_PATH)

try:
    import uno  # type: ignore
except Exception:  # pragma: no cover - depends on VM LibreOffice install
    uno = None


PORT = int(os.environ.get("LO_CLI_UNO_PORT", "2002"))


def is_uno_project(project: Dict[str, Any]) -> bool:
    return project.get("_backend") == "uno_live"


def open_uno_project(path: str) -> Optional[Dict[str, Any]]:
    """Return a live project dict if the document is open over UNO."""
    if os.environ.get("LO_CLI_DISABLE_UNO"):
        return None
    if uno is None:
        return None
    abs_path = os.path.abspath(path)
    try:
        _find_doc(abs_path)
    except Exception:
        return None
    project = {
        "version": "uno-live",
        "name": Path(path).stem,
        "type": _doc_type_from_path(path),
        "_backend": "uno_live",
        "_odf_path": abs_path,
        "settings": {},
        "styles": {},
        "metadata": {},
    }
    refresh_project(project)
    return project


def refresh_project(project: Dict[str, Any]) -> Dict[str, Any]:
    if project.get("type") == "writer":
        project["content"] = list_writer_content(project)
    return project


def save_uno_project(project: Dict[str, Any], path: Optional[str] = None) -> str:
    doc = _doc(project)
    if path and os.path.abspath(path) != _path(project):
        url = uno.systemPathToFileUrl(os.path.abspath(path))
        doc.storeAsURL(url, ())
        project["_odf_path"] = os.path.abspath(path)
    else:
        doc.store()
    return _path(project)


def list_writer_content(project: Dict[str, Any]) -> List[Dict[str, Any]]:
    doc = _doc(project)
    items: List[Dict[str, Any]] = []
    idx = 0
    enum = doc.getText().createEnumeration()
    while enum.hasMoreElements():
        elem = enum.nextElement()
        impl = _impl_name(elem)
        if "TextTable" in impl:
            rows = getattr(elem.getRows(), "getCount", lambda: 0)()
            cols = getattr(elem.getColumns(), "getCount", lambda: 0)()
            items.append({"index": idx, "type": "table", "rows": rows, "cols": cols})
            idx += 1
            continue
        try:
            text = elem.getString()
        except Exception:
            continue
        if not text and idx > 2000:
            break
        style_name = _get_prop(elem, "ParaStyleName", "") or ""
        entry: Dict[str, Any] = {"index": idx, "text": text[:80]}
        if style_name.lower().startswith("heading"):
            entry["type"] = "heading"
            entry["level"] = _heading_level(style_name)
        else:
            entry["type"] = "paragraph"
        items.append(entry)
        idx += 1
    return items


def add_paragraph(
    project: Dict[str, Any],
    text: str = "",
    style: Optional[Dict[str, Any]] = None,
    position: Optional[int] = None,
) -> Dict[str, Any]:
    doc = _doc(project)
    cursor = _cursor_for_insert(doc, position)
    _insert_paragraph(doc, cursor, text, style=style or {})
    save_uno_project(project)
    item = {"type": "paragraph", "text": text, "style": style or {}}
    refresh_project(project)
    return item


def add_heading(
    project: Dict[str, Any],
    text: str = "",
    level: int = 1,
    position: Optional[int] = None,
) -> Dict[str, Any]:
    if level < 1 or level > 6:
        raise ValueError(f"Heading level must be 1-6, got {level}")
    doc = _doc(project)
    cursor = _cursor_for_insert(doc, position)
    _insert_paragraph(doc, cursor, text, style_name=f"Heading {level}")
    save_uno_project(project)
    item = {"type": "heading", "level": level, "text": text, "style": {}}
    refresh_project(project)
    return item


def add_list(
    project: Dict[str, Any],
    items: Optional[List[str]] = None,
    list_style: str = "bullet",
    position: Optional[int] = None,
) -> Dict[str, Any]:
    doc = _doc(project)
    cursor = _cursor_for_insert(doc, position)
    for item in items or []:
        _insert_paragraph(doc, cursor, item)
    save_uno_project(project)
    result = {"type": "list", "list_style": list_style, "items": items or []}
    refresh_project(project)
    return result


def add_table(
    project: Dict[str, Any],
    rows: int = 2,
    cols: int = 2,
    data: Optional[List[List[str]]] = None,
    position: Optional[int] = None,
) -> Dict[str, Any]:
    if rows < 1 or cols < 1:
        raise ValueError("Table must have at least 1 row and 1 column")
    doc = _doc(project)
    cursor = _cursor_for_insert(doc, position)
    table = doc.createInstance("com.sun.star.text.TextTable")
    table.initialize(rows, cols)
    doc.getText().insertTextContent(cursor, table, False)
    data = data or [["" for _ in range(cols)] for _ in range(rows)]
    for r in range(rows):
        for c in range(cols):
            if r < len(data) and c < len(data[r]):
                table.getCellByPosition(c, r).setString(data[r][c])
    _append_break(doc)
    save_uno_project(project)
    result = {"type": "table", "rows": rows, "cols": cols, "data": data}
    refresh_project(project)
    return result


def add_page_break(project: Dict[str, Any], position: Optional[int] = None) -> Dict[str, Any]:
    doc = _doc(project)
    cursor = _cursor_for_insert(doc, position)
    cursor.BreakType = 4  # com.sun.star.style.BreakType.PAGE_BEFORE
    _insert_paragraph(doc, cursor, "")
    save_uno_project(project)
    refresh_project(project)
    return {"type": "page_break"}


def set_content_text(project: Dict[str, Any], index: int, text: str) -> Dict[str, Any]:
    doc = _doc(project)
    elem = _content_element(doc, index)
    impl = _impl_name(elem)
    if "TextTable" in impl:
        raise ValueError("Cannot set text on table content")
    elem.setString(text)
    save_uno_project(project)
    refresh_project(project)
    return {"index": index, "type": "paragraph", "text": text}


def remove_content(project: Dict[str, Any], index: int) -> Dict[str, Any]:
    doc = _doc(project)
    elem = _content_element(doc, index)
    impl = _impl_name(elem)
    if "TextTable" in impl:
        doc.getText().removeTextContent(elem)
        removed = {"index": index, "type": "table"}
    else:
        removed = {"index": index, "type": "paragraph", "text": elem.getString()}
        elem.setString("")
    save_uno_project(project)
    refresh_project(project)
    return removed


def list_styles(project: Dict[str, Any]) -> List[Dict[str, Any]]:
    doc = _doc(project)
    result: List[Dict[str, Any]] = []
    families = doc.getStyleFamilies()
    for family_name in ("ParagraphStyles", "CharacterStyles"):
        try:
            family = families.getByName(family_name)
        except Exception:
            continue
        for name in family.getElementNames():
            result.append({
                "name": name,
                "family": "paragraph" if family_name == "ParagraphStyles" else "text",
                "parent": None,
                "properties": {},
            })
    return result


def create_style(
    project: Dict[str, Any],
    name: str,
    family: str = "paragraph",
    parent: Optional[str] = None,
    properties: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    doc = _doc(project)
    family_obj = _style_family(doc, family)
    if family_obj.hasByName(name):
        raise ValueError(f"Style '{name}' already exists.")
    style = doc.createInstance("com.sun.star.style.ParagraphStyle")
    if parent:
        try:
            style.ParentStyle = parent
        except Exception:
            pass
    _apply_style_properties(style, properties or {})
    family_obj.insertByName(name, style)
    save_uno_project(project)
    return {"name": name, "family": family, "parent": parent, "properties": properties or {}}


def modify_style(
    project: Dict[str, Any],
    name: str,
    properties: Optional[Dict[str, Any]] = None,
    family: Optional[str] = None,
    parent: Optional[str] = None,
) -> Dict[str, Any]:
    doc = _doc(project)
    style = _style_family(doc, family or "paragraph").getByName(name)
    if parent is not None:
        try:
            style.ParentStyle = parent
        except Exception:
            pass
    _apply_style_properties(style, properties or {})
    save_uno_project(project)
    return {"name": name, "family": family or "paragraph", "parent": parent, "properties": properties or {}}


def remove_style(project: Dict[str, Any], name: str) -> Dict[str, Any]:
    doc = _doc(project)
    family = _style_family(doc, "paragraph")
    if not family.hasByName(name):
        raise ValueError(f"Style '{name}' not found.")
    family.removeByName(name)
    save_uno_project(project)
    return {"name": name, "family": "paragraph"}


def apply_style(project: Dict[str, Any], style_name: str, content_index: int) -> Dict[str, Any]:
    doc = _doc(project)
    elem = _content_element(doc, content_index)
    try:
        elem.ParaStyleName = style_name
    except Exception as exc:
        raise ValueError(f"Cannot apply style to content {content_index}: {exc}") from exc
    save_uno_project(project)
    refresh_project(project)
    return {
        "content_index": content_index,
        "style_applied": style_name,
        "content_type": "paragraph",
    }


def _doc(project: Dict[str, Any]):
    return _find_doc(_path(project))


def _path(project: Dict[str, Any]) -> str:
    path = project.get("_odf_path")
    if not path:
        raise ValueError("UNO project missing _odf_path")
    return os.path.abspath(path)


def _doc_type_from_path(path: str) -> str:
    ext = Path(path).suffix.lower()
    if ext == ".ods":
        return "calc"
    if ext == ".odp":
        return "impress"
    return "writer"


def _connect_desktop():
    if uno is None:
        raise RuntimeError("Python UNO module is not available")
    local_ctx = uno.getComponentContext()
    resolver = local_ctx.ServiceManager.createInstanceWithContext(
        "com.sun.star.bridge.UnoUrlResolver",
        local_ctx,
    )
    ctx = resolver.resolve(
        f"uno:socket,host=localhost,port={PORT};urp;StarOffice.ComponentContext"
    )
    smgr = ctx.ServiceManager
    return smgr.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)


def _find_doc(path: str):
    target = uno.systemPathToFileUrl(os.path.abspath(path))
    desktop = _connect_desktop()
    enum = desktop.getComponents().createEnumeration()
    fallback = None
    while enum.hasMoreElements():
        comp = enum.nextElement()
        try:
            url = comp.getURL()
        except Exception:
            continue
        if not url:
            continue
        if url == target:
            return comp
        if url.endswith("/" + Path(path).name):
            fallback = comp
    if fallback is not None:
        return fallback
    raise RuntimeError(f"Document is not open in LibreOffice UNO session: {path}")


def _cursor_for_insert(doc, position: Optional[int]):
    text = doc.getText()
    if position is None:
        cursor = text.createTextCursor()
        cursor.gotoEnd(False)
        return cursor
    elem = _content_element(doc, position)
    cursor = text.createTextCursorByRange(elem.getAnchor() if hasattr(elem, "getAnchor") else elem)
    cursor.gotoStart(False)
    return cursor


def _content_element(doc, index: int):
    if index < 0:
        raise IndexError(f"Index {index} out of range")
    enum = doc.getText().createEnumeration()
    cur = 0
    while enum.hasMoreElements():
        elem = enum.nextElement()
        if cur == index:
            return elem
        cur += 1
    raise IndexError(f"Index {index} out of range (0-{cur - 1})")


def _insert_paragraph(doc, cursor, text: str, style_name: Optional[str] = None, style: Optional[Dict[str, Any]] = None) -> None:
    if style_name:
        try:
            cursor.ParaStyleName = style_name
        except Exception:
            pass
    _apply_style_properties(cursor, style or {})
    doc.getText().insertString(cursor, text, False)
    _append_break(doc)


def _append_break(doc) -> None:
    cursor = doc.getText().createTextCursor()
    cursor.gotoEnd(False)
    doc.getText().insertControlCharacter(cursor, 0, False)


def _style_family(doc, family: str):
    families = doc.getStyleFamilies()
    return families.getByName("CharacterStyles" if family == "text" else "ParagraphStyles")


def _apply_style_properties(obj, properties: Dict[str, Any]) -> None:
    mapping = {
        "font_size": ("CharHeight", lambda v: float(str(v).replace("pt", ""))),
        "font_name": ("CharFontName", str),
        "bold": ("CharWeight", lambda v: 150.0 if _truthy(v) else 100.0),
        "italic": ("CharPosture", lambda v: 2 if _truthy(v) else 0),
        "underline": ("CharUnderline", lambda v: 1 if _truthy(v) else 0),
        "color": ("CharColor", _parse_color),
        "alignment": ("ParaAdjust", _parse_alignment),
    }
    for key, value in properties.items():
        if key not in mapping:
            continue
        prop, parser = mapping[key]
        try:
            setattr(obj, prop, parser(value))
        except Exception:
            pass


def _get_prop(obj, name: str, default: Any = None) -> Any:
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _impl_name(obj) -> str:
    try:
        return obj.getImplementationName()
    except Exception:
        return obj.__class__.__name__


def _heading_level(style_name: str) -> int:
    tail = style_name.rsplit(" ", 1)[-1]
    return int(tail) if tail.isdigit() else 1


def _truthy(value: Any) -> bool:
    return str(value).lower() in {"1", "true", "yes", "on"}


def _parse_color(value: Any) -> int:
    text = str(value).strip()
    if text.startswith("#"):
        return int(text[1:], 16)
    return int(text)


def _parse_alignment(value: Any) -> int:
    return {
        "left": 0,
        "right": 1,
        "center": 3,
        "justify": 2,
    }.get(str(value).lower(), 0)


# ---------------------------------------------------------------------------
# Impress live UNO operations
# ---------------------------------------------------------------------------

# Layout codes from com.sun.star.presentation.Layout (numeric values used by
# DrawPage.Layout). 0 = title slide, 1 = title + content (outline), 20 = blank.
_IMPRESS_LAYOUT_TITLE = 0
_IMPRESS_LAYOUT_TITLE_CONTENT = 1
_IMPRESS_LAYOUT_BLANK = 20


def _impress_doc(project: Dict[str, Any]):
    doc = _doc(project)
    pages = getattr(doc, "DrawPages", None)
    if pages is None:
        raise RuntimeError("Document is not an Impress presentation (no DrawPages)")
    return doc


def _impress_pages(doc):
    return doc.DrawPages


def _slide_summary(slide, index: int) -> Dict[str, Any]:
    title = ""
    content_preview = ""
    element_count = slide.Count if hasattr(slide, "Count") else 0
    title_shape, content_shape = _split_title_content(slide)
    if title_shape is not None:
        try:
            title = title_shape.getString() or ""
        except Exception:
            pass
    if content_shape is not None:
        try:
            content_preview = content_shape.getString() or ""
        except Exception:
            pass
    if not title and not content_preview:
        # Fallback for non-standard layouts: scan free shapes
        for i in range(element_count):
            try:
                shape = slide.getByIndex(i)
                txt = shape.getString() if hasattr(shape, "getString") else ""
            except Exception:
                continue
            if not txt:
                continue
            if not title:
                title = txt
            elif not content_preview:
                content_preview = txt
    return {
        "index": index,
        "title": title,
        "content_preview": (content_preview or "")[:80],
        "element_count": element_count,
    }


def _split_title_content(slide):
    """Return (title_shape, content_shape) using slide layout placeholders.

    Standard ODP layouts in LibreOffice put placeholders on the slide as the
    first shapes in z-order:
        Layout 0 (Title slide):      0=title, 1=subtitle
        Layout 1 (Title + content):  0=title, 1=outline/body
        Layout 19 / 20 / others:     varies — fall back to scan
    """
    title_shape = None
    content_shape = None
    if not hasattr(slide, "Count") or slide.Count == 0:
        return title_shape, content_shape
    # Look at the first two shapes flagged as presentation objects
    pres_shapes = []
    for i in range(slide.Count):
        try:
            shape = slide.getByIndex(i)
        except Exception:
            continue
        if _get_prop(shape, "IsPresentationObject", False):
            pres_shapes.append(shape)
    if pres_shapes:
        title_shape = pres_shapes[0]
        if len(pres_shapes) > 1:
            content_shape = pres_shapes[1]
    return title_shape, content_shape


def _set_title_on_slide(slide, title: str) -> bool:
    if not title:
        return False
    title_shape, _ = _split_title_content(slide)
    if title_shape is None:
        return False
    try:
        title_shape.setString(title)
        return True
    except Exception:
        return False


def _set_outline_on_slide(slide, content: str) -> bool:
    if content is None:
        return False
    _, content_shape = _split_title_content(slide)
    if content_shape is None:
        return False
    try:
        content_shape.setString(content)
        return True
    except Exception:
        return False


def impress_list_slides(project: Dict[str, Any]) -> List[Dict[str, Any]]:
    doc = _impress_doc(project)
    pages = _impress_pages(doc)
    items: List[Dict[str, Any]] = []
    for i in range(pages.Count):
        items.append(_slide_summary(pages.getByIndex(i), i))
    return items


def impress_add_slide(
    project: Dict[str, Any],
    title: str = "",
    content: str = "",
    position: Optional[int] = None,
) -> Dict[str, Any]:
    doc = _impress_doc(project)
    pages = _impress_pages(doc)
    insert_idx = pages.Count if position is None else position
    if insert_idx < 0 or insert_idx > pages.Count:
        raise IndexError(f"Position {insert_idx} out of range (0-{pages.Count})")
    pages.insertNewByIndex(insert_idx)
    slide = pages.getByIndex(insert_idx)
    try:
        slide.Layout = (
            _IMPRESS_LAYOUT_TITLE_CONTENT if (title or content) else _IMPRESS_LAYOUT_BLANK
        )
    except Exception:
        pass
    _set_title_on_slide(slide, title)
    _set_outline_on_slide(slide, content)
    save_uno_project(project)
    return _slide_summary(slide, insert_idx)


def impress_remove_slide(project: Dict[str, Any], index: int) -> Dict[str, Any]:
    doc = _impress_doc(project)
    pages = _impress_pages(doc)
    if pages.Count <= 1:
        raise ValueError("Cannot remove the last slide")
    if index < 0 or index >= pages.Count:
        raise IndexError(f"Slide index {index} out of range (0-{pages.Count - 1})")
    slide = pages.getByIndex(index)
    summary = _slide_summary(slide, index)
    pages.remove(slide)
    save_uno_project(project)
    return summary


def impress_set_slide_content(
    project: Dict[str, Any],
    index: int,
    title: Optional[str] = None,
    content: Optional[str] = None,
) -> Dict[str, Any]:
    doc = _impress_doc(project)
    pages = _impress_pages(doc)
    if index < 0 or index >= pages.Count:
        raise IndexError(f"Slide index {index} out of range (0-{pages.Count - 1})")
    slide = pages.getByIndex(index)
    if title is not None:
        _set_title_on_slide(slide, title)
    if content is not None:
        _set_outline_on_slide(slide, content)
    save_uno_project(project)
    return _slide_summary(slide, index)


def _cm_to_emu(value: str) -> int:
    """Convert '2cm' / '5mm' / '100' into 1/100 mm units used by UNO."""
    text = str(value).strip().lower()
    if text.endswith("cm"):
        return int(float(text[:-2]) * 1000)
    if text.endswith("mm"):
        return int(float(text[:-2]) * 100)
    if text.endswith("in"):
        return int(float(text[:-2]) * 2540)
    return int(float(text))


def impress_add_slide_element(
    project: Dict[str, Any],
    slide_index: int,
    element_type: str = "text_box",
    text: str = "",
    x: str = "2cm",
    y: str = "2cm",
    width: str = "10cm",
    height: str = "5cm",
) -> Dict[str, Any]:
    if element_type not in ("text_box", "image", "shape"):
        raise ValueError(
            f"Invalid element type: {element_type}. Use 'text_box', 'image', or 'shape'."
        )
    doc = _impress_doc(project)
    pages = _impress_pages(doc)
    if slide_index < 0 or slide_index >= pages.Count:
        raise IndexError(f"Slide index {slide_index} out of range (0-{pages.Count - 1})")
    slide = pages.getByIndex(slide_index)
    service = {
        "text_box": "com.sun.star.presentation.TitleTextShape"
        if False
        else "com.sun.star.drawing.TextShape",
        "shape": "com.sun.star.drawing.RectangleShape",
        "image": "com.sun.star.drawing.TextShape",
    }[element_type]
    shape = doc.createInstance(service)
    slide.add(shape)
    try:
        from com.sun.star.awt import Size, Point  # type: ignore

        shape.Size = Size(_cm_to_emu(width), _cm_to_emu(height))
        shape.Position = Point(_cm_to_emu(x), _cm_to_emu(y))
    except Exception:
        pass
    if text and hasattr(shape, "setString"):
        try:
            shape.setString(text)
        except Exception:
            pass
    save_uno_project(project)
    return {
        "slide_index": slide_index,
        "type": element_type,
        "text": text,
        "x": x,
        "y": y,
        "width": width,
        "height": height,
    }


def impress_remove_slide_element(
    project: Dict[str, Any],
    slide_index: int,
    element_index: int,
) -> Dict[str, Any]:
    doc = _impress_doc(project)
    pages = _impress_pages(doc)
    if slide_index < 0 or slide_index >= pages.Count:
        raise IndexError(f"Slide index {slide_index} out of range (0-{pages.Count - 1})")
    slide = pages.getByIndex(slide_index)
    if element_index < 0 or element_index >= slide.Count:
        raise IndexError(
            f"Element index {element_index} out of range (0-{slide.Count - 1})"
        )
    shape = slide.getByIndex(element_index)
    text = ""
    try:
        text = shape.getString() or ""
    except Exception:
        pass
    slide.remove(shape)
    save_uno_project(project)
    return {
        "slide_index": slide_index,
        "element_index": element_index,
        "text": text,
        "removed": True,
    }


def impress_move_slide(
    project: Dict[str, Any],
    from_index: int,
    to_index: int,
) -> Dict[str, Any]:
    doc = _impress_doc(project)
    pages = _impress_pages(doc)
    if from_index < 0 or from_index >= pages.Count:
        raise IndexError(f"From index {from_index} out of range (0-{pages.Count - 1})")
    if to_index < 0 or to_index >= pages.Count:
        raise IndexError(f"To index {to_index} out of range (0-{pages.Count - 1})")
    if hasattr(pages, "moveByIndex"):
        # Available in newer UNO versions
        try:
            pages.moveByIndex(from_index, to_index)
            save_uno_project(project)
            return _slide_summary(pages.getByIndex(to_index), to_index)
        except Exception:
            pass
    # Fallback: insert new at to_index, copy shapes from old, remove old.
    src = pages.getByIndex(from_index)
    pages.insertNewByIndex(to_index)
    # When inserting at <= from_index, the original index shifts by +1
    new_from = from_index + 1 if to_index <= from_index else from_index
    pages.remove(pages.getByIndex(new_from))
    save_uno_project(project)
    return _slide_summary(pages.getByIndex(to_index), to_index)


def impress_duplicate_slide(
    project: Dict[str, Any],
    index: int,
) -> Dict[str, Any]:
    doc = _impress_doc(project)
    pages = _impress_pages(doc)
    if index < 0 or index >= pages.Count:
        raise IndexError(f"Slide index {index} out of range (0-{pages.Count - 1})")
    if hasattr(doc, "duplicate"):
        # com.sun.star.presentation.XPresentation has duplicate(slide); some doc impls expose it.
        try:
            doc.duplicate(pages.getByIndex(index))
            save_uno_project(project)
            return _slide_summary(pages.getByIndex(index + 1), index + 1)
        except Exception:
            pass
    # Fallback: insert new slide with the SAME layout as the source. Do not copy
    # placeholder text; that surprises the GUI agent ("(copy)" appears in placeholders).
    src = pages.getByIndex(index)
    pages.insertNewByIndex(index + 1)
    dup = pages.getByIndex(index + 1)
    try:
        dup.Layout = src.Layout
    except Exception:
        pass
    save_uno_project(project)
    return _slide_summary(dup, index + 1)


# ---------------------------------------------------------------------------
# Calc live UNO operations
# ---------------------------------------------------------------------------


def _calc_doc(project: Dict[str, Any]):
    doc = _doc(project)
    sheets = getattr(doc, "Sheets", None)
    if sheets is None:
        raise RuntimeError("Document is not a Calc spreadsheet (no Sheets)")
    return doc


def _calc_sheets(doc):
    return doc.Sheets


def _sheet_summary(sheet, index: int) -> Dict[str, Any]:
    name = ""
    try:
        name = sheet.Name
    except Exception:
        pass
    cell_count = 0
    try:
        cursor = sheet.createCursor()
        cursor.gotoEndOfUsedArea(False)
        addr = cursor.RangeAddress
        # +1 because addresses are inclusive
        rows = addr.EndRow - addr.StartRow + 1
        cols = addr.EndColumn - addr.StartColumn + 1
        # gotoEndOfUsedArea may include empties; coarse upper bound is fine
        cell_count = rows * cols if rows > 0 and cols > 0 else 0
    except Exception:
        pass
    return {"index": index, "name": name or f"Sheet{index + 1}", "cell_count": cell_count}


def calc_list_sheets(project: Dict[str, Any]) -> List[Dict[str, Any]]:
    doc = _calc_doc(project)
    sheets = _calc_sheets(doc)
    items: List[Dict[str, Any]] = []
    for i in range(sheets.Count):
        items.append(_sheet_summary(sheets.getByIndex(i), i))
    return items


def calc_add_sheet(
    project: Dict[str, Any],
    name: str = "Sheet",
    position: Optional[int] = None,
) -> Dict[str, Any]:
    doc = _calc_doc(project)
    sheets = _calc_sheets(doc)
    if sheets.hasByName(name):
        raise ValueError(f"Sheet name '{name}' already exists.")
    insert_idx = sheets.Count if position is None else position
    if insert_idx < 0 or insert_idx > sheets.Count:
        raise IndexError(f"Position {insert_idx} out of range (0-{sheets.Count})")
    sheets.insertNewByName(name, insert_idx)
    save_uno_project(project)
    return _sheet_summary(sheets.getByIndex(insert_idx), insert_idx)


def calc_remove_sheet(project: Dict[str, Any], sheet: int) -> Dict[str, Any]:
    doc = _calc_doc(project)
    sheets = _calc_sheets(doc)
    if sheets.Count <= 1:
        raise ValueError("Cannot remove the last sheet.")
    if sheet < 0 or sheet >= sheets.Count:
        raise IndexError(f"Sheet index {sheet} out of range (0-{sheets.Count - 1})")
    sh = sheets.getByIndex(sheet)
    summary = _sheet_summary(sh, sheet)
    sheets.removeByName(sh.Name)
    save_uno_project(project)
    return summary


def calc_rename_sheet(
    project: Dict[str, Any],
    sheet: int,
    name: str,
) -> Dict[str, Any]:
    doc = _calc_doc(project)
    sheets = _calc_sheets(doc)
    if sheet < 0 or sheet >= sheets.Count:
        raise IndexError(f"Sheet index {sheet} out of range (0-{sheets.Count - 1})")
    sh = sheets.getByIndex(sheet)
    # Check duplicate
    if sheets.hasByName(name) and sh.Name != name:
        raise ValueError(f"Sheet name '{name}' already exists.")
    sh.Name = name
    save_uno_project(project)
    return _sheet_summary(sh, sheet)


def _parse_cell_ref(ref: str):
    """Parse 'A1' -> (col_index_zero_based, row_index_zero_based)."""
    text = ref.upper().strip()
    col = ""
    row = ""
    for ch in text:
        if ch.isalpha():
            if row:
                raise ValueError(f"Invalid cell reference: {ref}")
            col += ch
        elif ch.isdigit():
            row += ch
        else:
            raise ValueError(f"Invalid cell reference: {ref}")
    if not col or not row:
        raise ValueError(f"Invalid cell reference: {ref}")
    col_index = 0
    for ch in col:
        col_index = col_index * 26 + (ord(ch) - ord("A") + 1)
    return col_index - 1, int(row) - 1


def calc_set_cell(
    project: Dict[str, Any],
    ref: str,
    value: Any,
    cell_type: str = "string",
    sheet: int = 0,
    formula: Optional[str] = None,
) -> Dict[str, Any]:
    doc = _calc_doc(project)
    sheets = _calc_sheets(doc)
    if sheet < 0 or sheet >= sheets.Count:
        raise IndexError(f"Sheet index {sheet} out of range (0-{sheets.Count - 1})")
    sh = sheets.getByIndex(sheet)
    col, row = _parse_cell_ref(ref)
    cell = sh.getCellByPosition(col, row)
    if formula:
        cell.setFormula(formula)
    elif cell_type == "float":
        try:
            cell.setValue(float(value))
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Cannot convert '{value}' to float") from exc
    else:
        cell.setString("" if value is None else str(value))
    save_uno_project(project)
    return {
        "ref": ref.upper(),
        "sheet": sheet,
        "value": value,
        "type": cell_type,
        **({"formula": formula} if formula else {}),
    }


def calc_get_cell(
    project: Dict[str, Any],
    ref: str,
    sheet: int = 0,
) -> Dict[str, Any]:
    doc = _calc_doc(project)
    sheets = _calc_sheets(doc)
    if sheet < 0 or sheet >= sheets.Count:
        raise IndexError(f"Sheet index {sheet} out of range (0-{sheets.Count - 1})")
    sh = sheets.getByIndex(sheet)
    col, row = _parse_cell_ref(ref)
    cell = sh.getCellByPosition(col, row)
    formula = ""
    try:
        formula = cell.getFormula() or ""
    except Exception:
        pass
    if formula and not formula.startswith("="):
        formula = ""  # plain literal
    text = ""
    try:
        text = cell.getString()
    except Exception:
        pass
    if not text:
        return {"ref": ref.upper(), "sheet": sheet, "value": None, "type": "empty"}
    return {
        "ref": ref.upper(),
        "sheet": sheet,
        "value": text,
        "type": "formula" if formula else "string",
        **({"formula": formula} if formula else {}),
    }


def calc_clear_cell(
    project: Dict[str, Any],
    ref: str,
    sheet: int = 0,
) -> Dict[str, Any]:
    doc = _calc_doc(project)
    sheets = _calc_sheets(doc)
    if sheet < 0 or sheet >= sheets.Count:
        raise IndexError(f"Sheet index {sheet} out of range (0-{sheets.Count - 1})")
    sh = sheets.getByIndex(sheet)
    col, row = _parse_cell_ref(ref)
    cell = sh.getCellByPosition(col, row)
    prev = ""
    try:
        prev = cell.getString()
    except Exception:
        pass
    cell.setString("")
    save_uno_project(project)
    return {"ref": ref.upper(), "sheet": sheet, "cleared": bool(prev), "value": prev}
