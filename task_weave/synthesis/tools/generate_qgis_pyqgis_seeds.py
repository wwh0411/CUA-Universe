"""Generate QGIS seed packages with PyQGIS inside the QGIS overlay VM."""

from __future__ import annotations

import argparse
import json
import os
import tarfile
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from generate_gmq_overlay_seeds import (
    QGIS_COLORS,
    QGIS_POINT_SYMBOLS,
    QGIS_TOPICS,
    _collect_extent,
    _context_feature_collection,
    _extent_text,
    _geojson_feature_collection,
    _secondary_geometry,
    _tar_dir,
    _write,
)


def _qcolor(rgba: str):
    from qgis.PyQt.QtGui import QColor

    r, g, b, a = [int(part) for part in rgba.split(",")]
    color = QColor(r, g, b)
    color.setAlpha(a)
    return color


def _init_qgis():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from qgis.core import QgsApplication

    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    app.initQgis()
    return app


def _style_layer(layer, geometry: str, color_rgba: str, label_field: str, idx: int) -> None:
    from qgis.PyQt.QtGui import QFont
    from qgis.core import (
        QgsCategorizedSymbolRenderer,
        QgsPalLayerSettings,
        QgsRendererCategory,
        QgsSymbol,
        QgsTextBufferSettings,
        QgsTextFormat,
        QgsVectorLayerSimpleLabeling,
        Qgis,
    )

    if geometry == "point":
        categories = []
        for status, color, size in [
            ("planned", color_rgba, 5.6),
            ("active", "35,139,69,255", 6.2),
            ("priority", "203,24,29,255", 7.0),
            ("review", "117,107,177,255", 5.8),
            ("watch", "255,127,0,255", 5.8),
        ]:
            symbol = QgsSymbol.defaultSymbol(layer.geometryType())
            marker = symbol.symbolLayer(0)
            if hasattr(marker, "setColor"):
                marker.setColor(_qcolor(color))
            if hasattr(marker, "setStrokeColor"):
                marker.setStrokeColor(_qcolor("20,20,20,255"))
            if hasattr(marker, "setSize"):
                marker.setSize(size)
            categories.append(QgsRendererCategory(status, symbol, status))
        layer.setRenderer(QgsCategorizedSymbolRenderer("status", categories))
    elif geometry == "linestring":
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        line = symbol.symbolLayer(0)
        if hasattr(line, "setColor"):
            line.setColor(_qcolor(color_rgba))
        if hasattr(line, "setWidth"):
            line.setWidth(1.25)
        layer.renderer().setSymbol(symbol)
    else:
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        fill = symbol.symbolLayer(0)
        if hasattr(fill, "setColor"):
            fill.setColor(_qcolor(color_rgba))
        if hasattr(fill, "setStrokeColor"):
            fill.setStrokeColor(_qcolor("60,60,60,255"))
        if hasattr(fill, "setStrokeWidth"):
            fill.setStrokeWidth(0.35)
        layer.renderer().setSymbol(symbol)

    settings = QgsPalLayerSettings()
    settings.fieldName = label_field
    settings.enabled = True
    text_format = QgsTextFormat()
    font = QFont("DejaVu Sans", 9)
    text_format.setFont(font)
    text_format.setSize(9)
    buffer = QgsTextBufferSettings()
    buffer.setEnabled(True)
    buffer.setSize(1.0)
    buffer.setColor(_qcolor("255,255,255,220"))
    text_format.setBuffer(buffer)
    settings.setFormat(text_format)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)


def _add_layout(project, title: str, extent_text: str):
    from qgis.PyQt.QtGui import QFont
    from qgis.core import (
        QgsLayoutItemLabel,
        QgsLayoutItemLegend,
        QgsLayoutItemMap,
        QgsLayoutPoint,
        QgsLayoutSize,
        QgsPrintLayout,
        QgsRectangle,
        QgsUnitTypes,
    )

    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName("Main Map")
    manager = project.layoutManager()
    old = manager.layoutByName("Main Map")
    if old:
        manager.removeLayout(old)
    manager.addLayout(layout)

    label = QgsLayoutItemLabel(layout)
    label.setText(title)
    font = QFont("DejaVu Sans", 18)
    font.setBold(True)
    label.setFont(font)
    label.adjustSizeToText()
    label.attemptMove(QgsLayoutPoint(12, 8, QgsUnitTypes.LayoutMillimeters))
    label.attemptResize(QgsLayoutSize(190, 12, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(label)

    xmin, ymin, xmax, ymax = [float(part) for part in extent_text.split(",")]
    map_item = QgsLayoutItemMap(layout)
    map_item.attemptMove(QgsLayoutPoint(12, 24, QgsUnitTypes.LayoutMillimeters))
    map_item.attemptResize(QgsLayoutSize(246, 150, QgsUnitTypes.LayoutMillimeters))
    map_item.setExtent(QgsRectangle(xmin, ymin, xmax, ymax))
    layout.addLayoutItem(map_item)

    legend = QgsLayoutItemLegend(layout)
    legend.setTitle("Layers")
    legend.setLinkedMap(map_item)
    legend.attemptMove(QgsLayoutPoint(264, 26, QgsUnitTypes.LayoutMillimeters))
    legend.attemptResize(QgsLayoutSize(52, 82, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(legend)
    return layout


def _inject_mapcanvas(project_path: Path, extent_text: str) -> None:
    xmin, ymin, xmax, ymax = extent_text.split(",")
    mapcanvas = f"""
  <mapcanvas name="theMapCanvas" annotationsVisible="1">
    <units>degrees</units>
    <extent>
      <xmin>{escape(xmin)}</xmin>
      <ymin>{escape(ymin)}</ymin>
      <xmax>{escape(xmax)}</xmax>
      <ymax>{escape(ymax)}</ymax>
    </extent>
    <rotation>0</rotation>
    <destinationsrs>
      <spatialrefsys>
        <authid>EPSG:4326</authid>
      </spatialrefsys>
    </destinationsrs>
  </mapcanvas>
"""
    xml = project_path.read_text(encoding="utf-8", errors="ignore")
    if "<mapcanvas" in xml:
        start = xml.find("<mapcanvas")
        end = xml.find("</mapcanvas>", start)
        if end != -1:
            xml = xml[:start] + mapcanvas + xml[end + len("</mapcanvas>") :]
    else:
        marker = "<projectlayers>"
        idx = xml.find(marker)
        if idx != -1:
            xml = xml[:idx] + mapcanvas + xml[idx:]
    project_path.write_text(xml, encoding="utf-8")


def _write_project(seed_dir: Path, seed_id: str, slug: str, title: str, geometry: str, layers: list[str], fields: list[str], idx: int) -> dict:
    from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsVectorLayer

    data_dir = seed_dir / "data"
    primary = _geojson_feature_collection(layers[0], geometry, fields, idx, 0)
    secondary_geometry = _secondary_geometry(geometry)
    secondary = _geojson_feature_collection(layers[1], secondary_geometry, fields, idx, 1)
    data_extent = _collect_extent([primary, secondary])
    context_name = f"{slug.replace('-', '_')}_context"
    context = _context_feature_collection(context_name, data_extent, fields)
    collections = [(layers[0], geometry, primary), (layers[1], secondary_geometry, secondary), (context_name, "polygon", context)]

    for name, _, collection in collections:
        _write(data_dir / f"{name}.geojson", json.dumps(collection, ensure_ascii=False, indent=2))

    project = QgsProject()
    project.clear()
    project.setTitle(title)
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    project.setFileName(str(seed_dir / f"{seed_id}.qgs"))

    layer_details = []
    for layer_idx, (name, geom, collection) in enumerate(collections):
        layer = QgsVectorLayer(str(data_dir / f"{name}.geojson"), name, "ogr")
        if not layer.isValid():
            raise RuntimeError(f"Invalid QGIS layer: {name}")
        color = "198,219,239,145" if name == context_name else QGIS_COLORS[(idx + layer_idx) % len(QGIS_COLORS)]
        _style_layer(layer, geom, color, fields[0], idx + layer_idx)
        project.addMapLayer(layer)
        layer_details.append(
            {
                "name": name,
                "geometry": geom,
                "feature_count": len(collection["features"]),
                "fields": fields + ["status"] + (["zone"] if name == context_name else []),
                "style": {
                    "color_rgba": color,
                    "renderer": "categorized by status" if geom == "point" else "single symbol",
                    "label_field": fields[0],
                },
            }
        )

    full_extent = _collect_extent([primary, secondary, context])
    extent_text = _extent_text(full_extent)
    _add_layout(project, title, extent_text)
    project_path = seed_dir / f"{seed_id}.qgs"
    if not project.write(str(project_path)):
        raise RuntimeError(f"Failed to write project: {seed_id}")
    _inject_mapcanvas(project_path, extent_text)

    return {
        "layer_details": layer_details,
        "extent_text": extent_text,
        "collections": collections,
    }


def generate(out_dir: Path, remote_root: str = "") -> list[dict]:
    resources = out_dir / "resources"
    resources.mkdir(parents=True, exist_ok=True)
    manifest = []
    qgis_app = _init_qgis()
    try:
        for idx, (slug, title, geometry, layers, fields) in enumerate(QGIS_TOPICS, start=1):
            seed_id = f"qgis_{slug.replace('-', '_')}_{idx:02d}"
            with tempfile.TemporaryDirectory() as td:
                project_dir = Path(td) / seed_id
                project_dir.mkdir(parents=True, exist_ok=True)
                result = _write_project(project_dir, seed_id, slug, title, geometry, layers, fields, idx)
                _write(
                    project_dir / "README_seed.md",
                    (
                        f"# {title}\n\n"
                        f"PyQGIS-generated seed with styled layers, labels, context polygons, "
                        f"and Main Map layout extent {result['extent_text']}.\n"
                    ),
                )
                archive = resources / f"{seed_id}.tgz"
                _tar_dir(project_dir, archive)

            layer_names = [detail["name"] for detail in result["layer_details"]]
            local_path = archive
            if remote_root:
                local_path = Path(remote_root) / "cache" / "qgis_seeds" / "resources" / archive.name
            manifest.append(
                {
                    "seed_id": seed_id,
                    "local_path": str(local_path),
                    "format": "tgz",
                    "file_size": archive.stat().st_size,
                    "downloaded": True,
                    "tags": ["qgis", "overlay", "gis-project", "pyqgis", geometry, slug],
                    "metadata": {
                        "project_name": title,
                        "seed_summary": (
                            f"PyQGIS-generated QGIS project for {title}: styled visible layers, "
                            "labels, context area polygons, and a non-empty Main Map layout."
                        ),
                        "project_file": f"{seed_id}.qgs",
                        "layer_names": layer_names,
                        "layer_details": result["layer_details"],
                        "feature_counts": {detail["name"]: detail["feature_count"] for detail in result["layer_details"]},
                        "layout_names": ["Main Map"],
                        "layout_item_count": 3,
                        "layout_items": [
                            {"layout": "Main Map", "type": "label", "text": title},
                            {"layout": "Main Map", "type": "map", "extent": result["extent_text"]},
                            {"layout": "Main Map", "type": "legend"},
                        ],
                        "map_extent": result["extent_text"],
                        "visual_description": (
                            f"{title} has visible {', '.join(layer_names)} layers with labels, "
                            "colored symbology, and an exportable Main Map layout."
                        ),
                        "geometry_focus": geometry,
                        "attribute_fields": fields + ["status"],
                        "task_affordances": [
                            "Inspect visible map layers and labels in the QGIS canvas.",
                            "Use the existing Main Map layout with map, title, and legend items.",
                            "Restyle or label the named layers, then verify the GUI refresh.",
                            "Export PDF/PNG from the existing layout after a visible edit.",
                        ],
                        "likely_task_focus": ["layer styling", "labels", "feature inspection", "layout edits", "processing/export"],
                        "avoid_task_patterns": ["do not export a blank layout", "do not create tasks that ignore the existing visible layers"],
                    },
                }
            )
    finally:
        # QGIS 3.22 can segfault during offscreen teardown after layout/style work.
        # The process is short-lived, so let OS cleanup handle it.
        _ = qgis_app

    _write(out_dir / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default="/tmp/qgis_pyqgis_seeds")
    parser.add_argument("--remote-root", default="")
    args = parser.parse_args()
    manifest = generate(Path(args.out_dir), remote_root=args.remote_root)
    print(f"generated qgis={len(manifest)} out_dir={args.out_dir}")


if __name__ == "__main__":
    main()
