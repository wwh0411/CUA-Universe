"""LibreOffice CLI - Writer (word processor) module."""

from typing import Dict, Any, List, Optional

from cli_anything.libreoffice.core import odf_file, uno_live


def _ensure_writer(project: Dict[str, Any]) -> None:
    """Ensure the project is a Writer document."""
    if project.get("type") != "writer":
        raise ValueError(
            f"Document type is '{project.get('type')}', expected 'writer'."
        )
    if "content" not in project:
        project["content"] = []


def add_paragraph(
    project: Dict[str, Any],
    text: str = "",
    style: Optional[Dict] = None,
    position: Optional[int] = None,
) -> Dict[str, Any]:
    """Add a paragraph to the document."""
    if uno_live.is_uno_project(project):
        return uno_live.add_paragraph(project, text=text, style=style, position=position)
    if odf_file.is_odf_project(project):
        return odf_file.add_paragraph(project, text=text, style=style, position=position)
    _ensure_writer(project)
    item = {
        "type": "paragraph",
        "text": text,
        "style": style or {},
    }
    if position is not None:
        if position < 0 or position > len(project["content"]):
            raise IndexError(
                f"Position {position} out of range "
                f"(0-{len(project['content'])})"
            )
        project["content"].insert(position, item)
    else:
        project["content"].append(item)
    return item


def add_heading(
    project: Dict[str, Any],
    text: str = "",
    level: int = 1,
    style: Optional[Dict] = None,
    position: Optional[int] = None,
) -> Dict[str, Any]:
    """Add a heading to the document."""
    if uno_live.is_uno_project(project):
        return uno_live.add_heading(project, text=text, level=level, position=position)
    if odf_file.is_odf_project(project):
        return odf_file.add_heading(project, text=text, level=level, position=position)
    _ensure_writer(project)
    if level < 1 or level > 6:
        raise ValueError(f"Heading level must be 1-6, got {level}")
    item = {
        "type": "heading",
        "level": level,
        "text": text,
        "style": style or {},
    }
    if position is not None:
        if position < 0 or position > len(project["content"]):
            raise IndexError(
                f"Position {position} out of range "
                f"(0-{len(project['content'])})"
            )
        project["content"].insert(position, item)
    else:
        project["content"].append(item)
    return item


def add_list(
    project: Dict[str, Any],
    items: Optional[List[str]] = None,
    list_style: str = "bullet",
    position: Optional[int] = None,
) -> Dict[str, Any]:
    """Add a list to the document."""
    if uno_live.is_uno_project(project):
        return uno_live.add_list(project, items=items, list_style=list_style, position=position)
    if odf_file.is_odf_project(project):
        return odf_file.add_list(project, items=items, list_style=list_style, position=position)
    _ensure_writer(project)
    if list_style not in ("bullet", "number"):
        raise ValueError(
            f"Invalid list style: {list_style}. Use 'bullet' or 'number'."
        )
    item = {
        "type": "list",
        "list_style": list_style,
        "items": items or [],
    }
    if position is not None:
        if position < 0 or position > len(project["content"]):
            raise IndexError(
                f"Position {position} out of range "
                f"(0-{len(project['content'])})"
            )
        project["content"].insert(position, item)
    else:
        project["content"].append(item)
    return item


def add_table(
    project: Dict[str, Any],
    rows: int = 2,
    cols: int = 2,
    data: Optional[List[List[str]]] = None,
    position: Optional[int] = None,
) -> Dict[str, Any]:
    """Add a table to the document."""
    if uno_live.is_uno_project(project):
        return uno_live.add_table(project, rows=rows, cols=cols, data=data, position=position)
    if odf_file.is_odf_project(project):
        return odf_file.add_table(project, rows=rows, cols=cols, data=data, position=position)
    _ensure_writer(project)
    if rows < 1 or cols < 1:
        raise ValueError(f"Table must have at least 1 row and 1 column")
    if data is None:
        data = [["" for _ in range(cols)] for _ in range(rows)]
    item = {
        "type": "table",
        "rows": rows,
        "cols": cols,
        "data": data,
    }
    if position is not None:
        if position < 0 or position > len(project["content"]):
            raise IndexError(
                f"Position {position} out of range "
                f"(0-{len(project['content'])})"
            )
        project["content"].insert(position, item)
    else:
        project["content"].append(item)
    return item


def list_tables(project: Dict[str, Any]) -> List[Dict[str, Any]]:
    """List Writer tables with row/column counts and cell previews."""
    if uno_live.is_uno_project(project):
        raise ValueError("writer table list is not supported for live UNO projects")
    if odf_file.is_odf_project(project):
        return odf_file.list_tables(project)
    _ensure_writer(project)
    result = []
    table_index = 0
    for content_index, item in enumerate(project.get("content", [])):
        if item.get("type") != "table":
            continue
        data = _normalized_table_data(item)
        result.append({
            "table_index": table_index,
            "content_index": content_index,
            "rows": len(data),
            "cols": max((len(row) for row in data), default=0),
            "preview": [row[:] for row in data[:5]],
        })
        table_index += 1
    return result


def insert_table_row(
    project: Dict[str, Any],
    table_index: int,
    after_row: Optional[int] = None,
    values: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Insert a row into a Writer table."""
    if uno_live.is_uno_project(project):
        raise ValueError("writer table insert-row is not supported for live UNO projects")
    if odf_file.is_odf_project(project):
        return odf_file.insert_table_row(project, table_index, after_row=after_row, values=values)
    table = _table_by_index(project, table_index)
    data = _normalized_table_data(table)
    cols = max(int(table.get("cols", 0) or 0), max((len(row) for row in data), default=0), len(values or []), 1)
    row_values = list(values or [])
    row_values.extend([""] * (cols - len(row_values)))
    insert_at = len(data) if after_row is None else after_row + 1
    if insert_at < 0 or insert_at > len(data):
        raise IndexError(f"Insert row position {insert_at} out of range (0-{len(data)})")
    data.insert(insert_at, row_values[:cols])
    _set_table_data(table, data, cols)
    return {"table_index": table_index, "row": insert_at, "values": row_values[:cols]}


def set_table_cell(
    project: Dict[str, Any],
    table_index: int,
    row: int,
    col: int,
    text: str,
) -> Dict[str, Any]:
    """Set one Writer table cell by zero-based row/column index."""
    if uno_live.is_uno_project(project):
        raise ValueError("writer table set-cell is not supported for live UNO projects")
    if odf_file.is_odf_project(project):
        return odf_file.set_table_cell(project, table_index, row, col, text)
    table = _table_by_index(project, table_index)
    data = _normalized_table_data(table)
    if row < 0 or row >= len(data):
        raise IndexError(f"Row {row} out of range (0-{len(data) - 1})")
    cols = max(int(table.get("cols", 0) or 0), max((len(r) for r in data), default=0), col + 1)
    if col < 0:
        raise IndexError("Column must be >= 0")
    for row_values in data:
        row_values.extend([""] * (cols - len(row_values)))
    data[row][col] = text
    _set_table_data(table, data, cols)
    return {"table_index": table_index, "row": row, "col": col, "text": text}


def set_table_row_background(
    project: Dict[str, Any],
    table_index: int,
    row: int,
    color: str,
) -> Dict[str, Any]:
    """Set a Writer table row background color."""
    if uno_live.is_uno_project(project):
        raise ValueError("writer table set-row-background is not supported for live UNO projects")
    if odf_file.is_odf_project(project):
        return odf_file.set_table_row_background(project, table_index, row, color)
    table = _table_by_index(project, table_index)
    data = _normalized_table_data(table)
    if row < 0 or row >= len(data):
        raise IndexError(f"Row {row} out of range (0-{len(data) - 1})")
    row_styles = table.setdefault("row_styles", {})
    row_styles[str(row)] = {"background": color}
    return {"table_index": table_index, "row": row, "background": color}


def add_page_break(
    project: Dict[str, Any],
    position: Optional[int] = None,
) -> Dict[str, Any]:
    """Add a page break to the document."""
    if uno_live.is_uno_project(project):
        return uno_live.add_page_break(project, position=position)
    if odf_file.is_odf_project(project):
        return odf_file.add_page_break(project, position=position)
    _ensure_writer(project)
    item = {"type": "page_break"}
    if position is not None:
        if position < 0 or position > len(project["content"]):
            raise IndexError(
                f"Position {position} out of range "
                f"(0-{len(project['content'])})"
            )
        project["content"].insert(position, item)
    else:
        project["content"].append(item)
    return item


def remove_content(
    project: Dict[str, Any],
    index: int,
) -> Dict[str, Any]:
    """Remove a content item by index."""
    if uno_live.is_uno_project(project):
        return uno_live.remove_content(project, index)
    if odf_file.is_odf_project(project):
        return odf_file.remove_content(project, index)
    _ensure_writer(project)
    content = project["content"]
    if not content:
        raise ValueError("No content to remove.")
    if index < 0 or index >= len(content):
        raise IndexError(
            f"Index {index} out of range (0-{len(content) - 1})"
        )
    return content.pop(index)


def list_content(project: Dict[str, Any]) -> List[Dict[str, Any]]:
    """List all content items with their indices."""
    if uno_live.is_uno_project(project):
        return uno_live.list_writer_content(project)
    if odf_file.is_odf_project(project):
        return odf_file.list_writer_content(project)
    _ensure_writer(project)
    result = []
    for i, item in enumerate(project.get("content", [])):
        entry = {
            "index": i,
            "type": item.get("type", "unknown"),
        }
        if item.get("type") == "heading":
            entry["level"] = item.get("level", 1)
            entry["text"] = item.get("text", "")[:80]
        elif item.get("type") == "paragraph":
            entry["text"] = item.get("text", "")[:80]
        elif item.get("type") == "list":
            entry["list_style"] = item.get("list_style", "bullet")
            entry["item_count"] = len(item.get("items", []))
        elif item.get("type") == "table":
            entry["rows"] = item.get("rows", 0)
            entry["cols"] = item.get("cols", 0)
        result.append(entry)
    return result


def get_content(project: Dict[str, Any], index: int) -> Dict[str, Any]:
    """Get a content item by index."""
    _ensure_writer(project)
    content = project.get("content", [])
    if index < 0 or index >= len(content):
        raise IndexError(
            f"Index {index} out of range (0-{len(content) - 1})"
        )
    return content[index]


def set_content_text(
    project: Dict[str, Any],
    index: int,
    text: str,
) -> Dict[str, Any]:
    """Set the text of a content item."""
    if uno_live.is_uno_project(project):
        return uno_live.set_content_text(project, index, text)
    if odf_file.is_odf_project(project):
        return odf_file.set_content_text(project, index, text)
    _ensure_writer(project)
    content = project.get("content", [])
    if index < 0 or index >= len(content):
        raise IndexError(
            f"Index {index} out of range (0-{len(content) - 1})"
        )
    item = content[index]
    if item["type"] not in ("paragraph", "heading"):
        raise ValueError(
            f"Cannot set text on content type '{item['type']}'"
        )
    item["text"] = text
    return item


def _table_by_index(project: Dict[str, Any], table_index: int) -> Dict[str, Any]:
    _ensure_writer(project)
    if table_index < 0:
        raise IndexError("Table index must be >= 0")
    current = 0
    for item in project.get("content", []):
        if item.get("type") != "table":
            continue
        if current == table_index:
            return item
        current += 1
    raise IndexError(f"Table index {table_index} out of range (0-{current - 1})")


def _normalized_table_data(table: Dict[str, Any]) -> List[List[str]]:
    data = [[str(cell) for cell in row] for row in table.get("data", [])]
    rows = max(int(table.get("rows", 0) or 0), len(data))
    cols = max(int(table.get("cols", 0) or 0), max((len(row) for row in data), default=0))
    while len(data) < rows:
        data.append([])
    for row in data:
        row.extend([""] * (cols - len(row)))
    return data


def _set_table_data(table: Dict[str, Any], data: List[List[str]], cols: int) -> None:
    table["data"] = data
    table["rows"] = len(data)
    table["cols"] = cols
