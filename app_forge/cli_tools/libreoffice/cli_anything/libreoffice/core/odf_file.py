"""Direct ODF file backend used when --project points at .odt/.ods/.odp.

This keeps the public CLI shape compatible with the JSON project backend while
allowing Writer commands to operate on real seed documents. The implementation
patches content.xml in-place and preserves all other ZIP entries.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional


NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
}

for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)


ODF_EXT_TO_TYPE = {
    ".odt": "writer",
    ".ods": "calc",
    ".odp": "impress",
}


def is_odf_path(path: str | None) -> bool:
    return bool(path and Path(path).suffix.lower() in ODF_EXT_TO_TYPE)


def is_odf_project(project: Dict[str, Any]) -> bool:
    return project.get("_backend") == "odf_file"


def open_odf_project(path: str) -> Dict[str, Any]:
    if not os.path.exists(path):
        raise FileNotFoundError(f"ODF file not found: {path}")
    ext = Path(path).suffix.lower()
    doc_type = ODF_EXT_TO_TYPE.get(ext)
    if not doc_type:
        raise ValueError(f"Unsupported ODF extension: {ext}")
    if not zipfile.is_zipfile(path):
        raise ValueError(f"Not a valid ODF ZIP file: {path}")
    project = {
        "version": "odf-file",
        "name": Path(path).stem,
        "type": doc_type,
        "_backend": "odf_file",
        "_odf_path": os.path.abspath(path),
        "settings": {},
        "styles": {},
        "metadata": {},
    }
    refresh_project(project)
    return project


def save_odf_project(project: Dict[str, Any], path: Optional[str] = None) -> str:
    src = _odf_path(project)
    dest = os.path.abspath(path or src)
    if dest != src:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copy2(src, dest)
        project["_odf_path"] = dest
    return dest


def refresh_project(project: Dict[str, Any]) -> Dict[str, Any]:
    if project.get("type") == "writer":
        project["content"] = list_writer_content(project)
    return project


def list_writer_content(project: Dict[str, Any]) -> List[Dict[str, Any]]:
    root = _read_content_root(project)
    text_body = _writer_body(root)
    items: List[Dict[str, Any]] = []
    content_elems = _writer_content_elements(text_body)
    for idx, elem in enumerate(content_elems):
        tag = _local(elem.tag)
        item: Dict[str, Any] = {"index": idx}
        if tag == "h":
            item.update({
                "type": "heading",
                "level": int(elem.get(_q("text", "outline-level"), "1") or 1),
                "text": _text_content(elem)[:80],
            })
        elif tag == "p":
            item.update({"type": "paragraph", "text": _text_content(elem)[:80]})
        elif tag == "list":
            item.update({
                "type": "list",
                "item_count": len(elem.findall(".//text:list-item", NS)),
                "list_style": "bullet",
            })
        elif tag == "table":
            rows = elem.findall("table:table-row", NS)
            cols = 0
            if rows:
                cols = len(rows[0].findall("table:table-cell", NS))
            item.update({"type": "table", "rows": len(rows), "cols": cols})
        else:
            item.update({"type": tag or "unknown"})
        items.append(item)
    return items


def list_tables(project: Dict[str, Any]) -> List[Dict[str, Any]]:
    root = _read_content_root(project)
    text_body = _writer_body(root)
    result: List[Dict[str, Any]] = []
    table_index = 0
    for content_index, elem in enumerate(_writer_content_elements(text_body)):
        if _local(elem.tag) != "table":
            continue
        data = _table_data(elem)
        result.append({
            "table_index": table_index,
            "content_index": content_index,
            "rows": len(data),
            "cols": max((len(row) for row in data), default=0),
            "preview": [row[:] for row in data[:5]],
        })
        table_index += 1
    return result


def list_styles(project: Dict[str, Any]) -> List[Dict[str, Any]]:
    root = _read_xml_member(project, "styles.xml")
    result: List[Dict[str, Any]] = []
    for elem in root.findall(".//style:style", NS):
        name = elem.get(_q("style", "name"))
        if not name:
            continue
        result.append({
            "name": name,
            "family": elem.get(_q("style", "family"), "paragraph"),
            "parent": elem.get(_q("style", "parent-style-name")),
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
    if family not in ("paragraph", "text"):
        raise ValueError(f"Invalid style family: {family}. Must be one of: paragraph, text")
    root = _read_xml_member(project, "styles.xml")
    if _find_style(root, name) is not None:
        raise ValueError(f"Style '{name}' already exists.")
    styles_parent = root.find("office:styles", NS)
    if styles_parent is None:
        styles_parent = root
    elem = ET.SubElement(styles_parent, _q("style", "style"))
    elem.set(_q("style", "name"), name)
    elem.set(_q("style", "family"), family)
    if parent:
        elem.set(_q("style", "parent-style-name"), parent)
    _set_style_properties(elem, properties or {})
    _write_xml_member(project, "styles.xml", root)
    project.setdefault("styles", {})[name] = {
        "family": family,
        "parent": parent,
        "properties": properties or {},
    }
    return {"name": name, "family": family, "parent": parent, "properties": properties or {}}


def modify_style(
    project: Dict[str, Any],
    name: str,
    properties: Optional[Dict[str, Any]] = None,
    family: Optional[str] = None,
    parent: Optional[str] = None,
) -> Dict[str, Any]:
    root = _read_xml_member(project, "styles.xml")
    elem = _find_style(root, name)
    if elem is None:
        raise ValueError(f"Style '{name}' not found.")
    if family is not None:
        elem.set(_q("style", "family"), family)
    if parent is not None:
        elem.set(_q("style", "parent-style-name"), parent)
    if properties:
        _set_style_properties(elem, properties)
    _write_xml_member(project, "styles.xml", root)
    return {
        "name": name,
        "family": elem.get(_q("style", "family"), "paragraph"),
        "parent": elem.get(_q("style", "parent-style-name")),
        "properties": properties or {},
    }


def remove_style(project: Dict[str, Any], name: str) -> Dict[str, Any]:
    root = _read_xml_member(project, "styles.xml")
    elem = _find_style(root, name)
    if elem is None:
        raise ValueError(f"Style '{name}' not found.")
    parent = _find_parent(root, elem)
    if parent is None:
        raise ValueError(f"Could not remove style '{name}'.")
    removed = {
        "name": name,
        "family": elem.get(_q("style", "family"), "paragraph"),
        "parent": elem.get(_q("style", "parent-style-name")),
    }
    parent.remove(elem)
    _write_xml_member(project, "styles.xml", root)
    project.get("styles", {}).pop(name, None)
    return removed


def apply_style(project: Dict[str, Any], style_name: str, content_index: int) -> Dict[str, Any]:
    root = _read_content_root(project)
    text_body = _writer_body(root)
    elems = _writer_content_elements(text_body)
    if content_index < 0 or content_index >= len(elems):
        raise IndexError(f"Content index {content_index} out of range (0-{len(elems) - 1})")
    elem = elems[content_index]
    elem.set(_q("text", "style-name"), style_name)
    _write_content_root(project, root)
    refresh_project(project)
    return {
        "content_index": content_index,
        "style_applied": style_name,
        "content_type": _item_from_element(content_index, elem).get("type"),
    }


def add_paragraph(
    project: Dict[str, Any],
    text: str = "",
    style: Optional[Dict[str, Any]] = None,
    position: Optional[int] = None,
) -> Dict[str, Any]:
    elem = ET.Element(_q("text", "p"))
    _apply_text_style(elem, style or {})
    elem.text = text
    _insert_writer_element(project, elem, position)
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
    elem = ET.Element(_q("text", "h"))
    elem.set(_q("text", "outline-level"), str(level))
    elem.text = text
    _insert_writer_element(project, elem, position)
    item = {"type": "heading", "level": level, "text": text, "style": {}}
    refresh_project(project)
    return item


def add_list(
    project: Dict[str, Any],
    items: Optional[List[str]] = None,
    list_style: str = "bullet",
    position: Optional[int] = None,
) -> Dict[str, Any]:
    if list_style not in ("bullet", "number"):
        raise ValueError(f"Invalid list style: {list_style}. Use 'bullet' or 'number'.")
    elem = ET.Element(_q("text", "list"))
    for value in items or []:
        li = ET.SubElement(elem, _q("text", "list-item"))
        p = ET.SubElement(li, _q("text", "p"))
        p.text = value
    _insert_writer_element(project, elem, position)
    item = {"type": "list", "list_style": list_style, "items": items or []}
    refresh_project(project)
    return item


def add_table(
    project: Dict[str, Any],
    rows: int = 2,
    cols: int = 2,
    data: Optional[List[List[str]]] = None,
    position: Optional[int] = None,
) -> Dict[str, Any]:
    if rows < 1 or cols < 1:
        raise ValueError("Table must have at least 1 row and 1 column")
    data = data or [["" for _ in range(cols)] for _ in range(rows)]
    table = ET.Element(_q("table", "table"))
    table.set(_q("table", "name"), "CLI Table")
    for r in range(rows):
        row = ET.SubElement(table, _q("table", "table-row"))
        for c in range(cols):
            cell = ET.SubElement(row, _q("table", "table-cell"))
            cell.set(_q("office", "value-type"), "string")
            p = ET.SubElement(cell, _q("text", "p"))
            p.text = data[r][c] if r < len(data) and c < len(data[r]) else ""
    _insert_writer_element(project, table, position)
    item = {"type": "table", "rows": rows, "cols": cols, "data": data}
    refresh_project(project)
    return item


def insert_table_row(
    project: Dict[str, Any],
    table_index: int,
    after_row: Optional[int] = None,
    values: Optional[List[str]] = None,
) -> Dict[str, Any]:
    root = _read_content_root(project)
    table = _writer_table_by_index(root, table_index)
    rows = table.findall("table:table-row", NS)
    cols = _table_col_count(table)
    values = list(values or [])
    cols = max(cols, len(values), 1)
    row_elem = _make_table_row(values, cols)
    insert_at = len(rows) if after_row is None else after_row + 1
    if insert_at < 0 or insert_at > len(rows):
        raise IndexError(f"Insert row position {insert_at} out of range (0-{len(rows)})")
    if insert_at == len(rows):
        table.append(row_elem)
    else:
        table.insert(list(table).index(rows[insert_at]), row_elem)
    _write_content_root(project, root)
    refresh_project(project)
    return {"table_index": table_index, "row": insert_at, "values": values + [""] * (cols - len(values))}


def set_table_cell(
    project: Dict[str, Any],
    table_index: int,
    row: int,
    col: int,
    text: str,
) -> Dict[str, Any]:
    root = _read_content_root(project)
    table = _writer_table_by_index(root, table_index)
    rows = table.findall("table:table-row", NS)
    if row < 0 or row >= len(rows):
        raise IndexError(f"Row {row} out of range (0-{len(rows) - 1})")
    if col < 0:
        raise IndexError("Column must be >= 0")
    cells = _ensure_row_cells(rows[row], col + 1)
    cell = cells[col]
    cell.set(_q("office", "value-type"), "string")
    for child in list(cell):
        cell.remove(child)
    para = ET.SubElement(cell, _q("text", "p"))
    para.text = text
    _write_content_root(project, root)
    refresh_project(project)
    return {"table_index": table_index, "row": row, "col": col, "text": text}


def set_table_row_background(
    project: Dict[str, Any],
    table_index: int,
    row: int,
    color: str,
) -> Dict[str, Any]:
    root = _read_content_root(project)
    table = _writer_table_by_index(root, table_index)
    rows = table.findall("table:table-row", NS)
    if row < 0 or row >= len(rows):
        raise IndexError(f"Row {row} out of range (0-{len(rows) - 1})")
    style_name = _ensure_row_background_style(root, color)
    rows[row].set(_q("table", "style-name"), style_name)
    _write_content_root(project, root)
    refresh_project(project)
    return {"table_index": table_index, "row": row, "background": color, "style": style_name}


def add_page_break(project: Dict[str, Any], position: Optional[int] = None) -> Dict[str, Any]:
    elem = ET.Element(_q("text", "p"))
    elem.set(_q("text", "style-name"), "CLI_Page_Break")
    _insert_writer_element(project, elem, position)
    refresh_project(project)
    return {"type": "page_break"}


def remove_content(project: Dict[str, Any], index: int) -> Dict[str, Any]:
    root = _read_content_root(project)
    text_body = _writer_body(root)
    elems = _writer_content_elements(text_body)
    if not elems:
        raise ValueError("No content to remove.")
    if index < 0 or index >= len(elems):
        raise IndexError(f"Index {index} out of range (0-{len(elems) - 1})")
    elem = elems[index]
    removed = _item_from_element(index, elem)
    text_body.remove(elem)
    _write_content_root(project, root)
    refresh_project(project)
    return removed


def set_content_text(project: Dict[str, Any], index: int, text: str) -> Dict[str, Any]:
    root = _read_content_root(project)
    text_body = _writer_body(root)
    elems = _writer_content_elements(text_body)
    if index < 0 or index >= len(elems):
        raise IndexError(f"Index {index} out of range (0-{len(elems) - 1})")
    elem = elems[index]
    if _local(elem.tag) not in ("p", "h"):
        raise ValueError(f"Cannot set text on content type '{_local(elem.tag)}'")
    for child in list(elem):
        elem.remove(child)
    elem.text = text
    _write_content_root(project, root)
    refresh_project(project)
    return _item_from_element(index, elem)


def copy_or_convert(project: Dict[str, Any], output_path: str, preset: str, overwrite: bool) -> Dict[str, Any]:
    from cli_anything.libreoffice.utils.lo_backend import convert_odf_to

    src = _odf_path(project)
    if os.path.exists(output_path) and not overwrite:
        raise FileExistsError(f"Output file exists: {output_path}. Use --overwrite.")
    ext = Path(src).suffix.lower()
    native_preset = {"writer": "odt", "calc": "ods", "impress": "odp"}.get(project.get("type"))
    if preset == native_preset or Path(output_path).suffix.lower() == ext:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        shutil.copy2(src, output_path)
        return {
            "output": os.path.abspath(output_path),
            "format": preset,
            "method": "odf-copy",
            "file_size": os.path.getsize(output_path),
        }
    return convert_odf_to(src, preset, output_path=output_path, overwrite=overwrite)


def _insert_writer_element(project: Dict[str, Any], elem: ET.Element, position: Optional[int]) -> None:
    root = _read_content_root(project)
    text_body = _writer_body(root)
    elems = _writer_content_elements(text_body)
    if position is not None:
        if position < 0 or position > len(elems):
            raise IndexError(f"Position {position} out of range (0-{len(elems)})")
        if position == len(elems):
            text_body.append(elem)
        else:
            insert_at = list(text_body).index(elems[position])
            text_body.insert(insert_at, elem)
    else:
        text_body.append(elem)
    _write_content_root(project, root)


def _read_content_root(project: Dict[str, Any]) -> ET.Element:
    return _read_xml_member(project, "content.xml")


def _write_content_root(project: Dict[str, Any], root: ET.Element) -> None:
    _write_xml_member(project, "content.xml", root)


def _read_xml_member(project: Dict[str, Any], member: str) -> ET.Element:
    path = _odf_path(project)
    with zipfile.ZipFile(path, "r") as zf:
        return ET.fromstring(zf.read(member))


def _write_xml_member(project: Dict[str, Any], member: str, root: ET.Element) -> None:
    path = _odf_path(project)
    xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    fd, tmp_path = tempfile.mkstemp(prefix="lo-cli-", suffix=Path(path).suffix)
    os.close(fd)
    try:
        with zipfile.ZipFile(path, "r") as zin, zipfile.ZipFile(tmp_path, "w") as zout:
            for info in zin.infolist():
                data = xml_bytes if info.filename == member else zin.read(info.filename)
                new_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                new_info.compress_type = info.compress_type
                new_info.comment = info.comment
                new_info.extra = info.extra
                new_info.internal_attr = info.internal_attr
                new_info.external_attr = info.external_attr
                zout.writestr(new_info, data)
        shutil.move(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


def _writer_body(root: ET.Element) -> ET.Element:
    body = root.find("office:body", NS)
    text_body = body.find("office:text", NS) if body is not None else None
    if text_body is None:
        raise ValueError("ODF file does not contain a Writer office:text body")
    return text_body


def _writer_content_elements(text_body: ET.Element) -> List[ET.Element]:
    allowed = {"p", "h", "list", "table"}
    return [child for child in list(text_body) if _local(child.tag) in allowed]


def _item_from_element(index: int, elem: ET.Element) -> Dict[str, Any]:
    tag = _local(elem.tag)
    if tag == "h":
        return {
            "index": index,
            "type": "heading",
            "level": int(elem.get(_q("text", "outline-level"), "1") or 1),
            "text": _text_content(elem),
        }
    if tag == "p":
        return {"index": index, "type": "paragraph", "text": _text_content(elem)}
    if tag == "list":
        return {
            "index": index,
            "type": "list",
            "items": [_text_content(li) for li in elem.findall("text:list-item", NS)],
        }
    if tag == "table":
        data = _table_data(elem)
        return {
            "index": index,
            "type": "table",
            "rows": len(data),
            "cols": max((len(row) for row in data), default=0),
            "preview": [row[:] for row in data[:5]],
        }
    return {"index": index, "type": tag}


def _apply_text_style(elem: ET.Element, style: Dict[str, Any]) -> None:
    alignment = style.get("alignment")
    if alignment:
        elem.set(_q("fo", "text-align"), str(alignment))


def _find_style(root: ET.Element, name: str) -> Optional[ET.Element]:
    for elem in root.findall(".//style:style", NS):
        if elem.get(_q("style", "name")) == name:
            return elem
    return None


def _find_parent(root: ET.Element, target: ET.Element) -> Optional[ET.Element]:
    for parent in root.iter():
        for child in list(parent):
            if child is target:
                return parent
    return None


def _set_style_properties(style_elem: ET.Element, properties: Dict[str, Any]) -> None:
    text_props = None
    para_props = None
    for child in list(style_elem):
        if child.tag == _q("style", "text-properties"):
            text_props = child
        elif child.tag == _q("style", "paragraph-properties"):
            para_props = child

    text_keys = {"font_size", "font_name", "bold", "italic", "underline", "color"}
    if any(key in properties for key in text_keys):
        text_props = text_props or ET.SubElement(style_elem, _q("style", "text-properties"))
        if "font_size" in properties:
            text_props.set(_q("fo", "font-size"), str(properties["font_size"]))
        if "font_name" in properties:
            text_props.set(_q("style", "font-name"), str(properties["font_name"]))
        if properties.get("bold"):
            text_props.set(_q("fo", "font-weight"), "bold")
        if properties.get("italic"):
            text_props.set(_q("fo", "font-style"), "italic")
        if properties.get("underline"):
            text_props.set(_q("style", "text-underline-style"), "solid")
        if "color" in properties:
            text_props.set(_q("fo", "color"), str(properties["color"]))

    if "alignment" in properties:
        para_props = para_props or ET.SubElement(style_elem, _q("style", "paragraph-properties"))
        para_props.set(_q("fo", "text-align"), str(properties["alignment"]))


def _odf_path(project: Dict[str, Any]) -> str:
    path = project.get("_odf_path")
    if not path:
        raise ValueError("ODF backend project is missing _odf_path")
    return os.path.abspath(path)


def _q(prefix: str, name: str) -> str:
    return f"{{{NS[prefix]}}}{name}"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _text_content(elem: ET.Element) -> str:
    return "".join(elem.itertext()).strip()


def _writer_table_by_index(root: ET.Element, table_index: int) -> ET.Element:
    if table_index < 0:
        raise IndexError("Table index must be >= 0")
    text_body = _writer_body(root)
    current = 0
    for elem in _writer_content_elements(text_body):
        if _local(elem.tag) != "table":
            continue
        if current == table_index:
            return elem
        current += 1
    raise IndexError(f"Table index {table_index} out of range (0-{current - 1})")


def _table_data(table: ET.Element) -> List[List[str]]:
    rows: List[List[str]] = []
    max_cols = 0
    for row_elem in table.findall("table:table-row", NS):
        row_values: List[str] = []
        for cell in row_elem.findall("table:table-cell", NS):
            repeat = int(cell.get(_q("table", "number-columns-repeated"), "1") or 1)
            value = _text_content(cell)
            for _ in range(max(1, min(repeat, 50))):
                row_values.append(value)
        rows.append(row_values)
        max_cols = max(max_cols, len(row_values))
    for row in rows:
        row.extend([""] * (max_cols - len(row)))
    return rows


def _table_col_count(table: ET.Element) -> int:
    cols = len(table.findall("table:table-column", NS))
    data_cols = max((len(row) for row in _table_data(table)), default=0)
    return max(cols, data_cols)


def _make_table_row(values: List[str], cols: int) -> ET.Element:
    row = ET.Element(_q("table", "table-row"))
    for col in range(cols):
        cell = ET.SubElement(row, _q("table", "table-cell"))
        cell.set(_q("office", "value-type"), "string")
        para = ET.SubElement(cell, _q("text", "p"))
        para.text = values[col] if col < len(values) else ""
    return row


def _ensure_row_cells(row: ET.Element, count: int) -> List[ET.Element]:
    cells = row.findall("table:table-cell", NS)
    while len(cells) < count:
        cell = ET.SubElement(row, _q("table", "table-cell"))
        cell.set(_q("office", "value-type"), "string")
        ET.SubElement(cell, _q("text", "p"))
        cells.append(cell)
    return cells


def _ensure_row_background_style(root: ET.Element, color: str) -> str:
    normalized = color.strip()
    if not normalized:
        raise ValueError("Background color cannot be empty")
    safe = "".join(ch if ch.isalnum() else "_" for ch in normalized).strip("_") or "color"
    style_name = f"CLI_Table_Row_BG_{safe}"
    auto_styles = root.find("office:automatic-styles", NS)
    if auto_styles is None:
        auto_styles = ET.Element(_q("office", "automatic-styles"))
        root.insert(0, auto_styles)
    for style in auto_styles.findall("style:style", NS):
        if style.get(_q("style", "name")) == style_name:
            return style_name
    style = ET.SubElement(auto_styles, _q("style", "style"))
    style.set(_q("style", "name"), style_name)
    style.set(_q("style", "family"), "table-row")
    props = ET.SubElement(style, _q("style", "table-row-properties"))
    props.set(_q("fo", "background-color"), normalized)
    return style_name
