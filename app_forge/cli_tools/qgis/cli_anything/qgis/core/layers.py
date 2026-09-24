"""Layer lifecycle helpers for cli-anything-qgis."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from cli_anything.qgis.core import project as project_mod
from cli_anything.qgis.utils.qgis_backend import QgisBackendError, ensure_qgis_app

FIELD_TYPES = {
    "int": ("integer", "Int", "Int"),
    "integer": ("integer", "Int", "Int"),
    "double": ("double", "Double", "Double"),
    "decimal": ("double", "Double", "Double"),
    "float": ("double", "Double", "Double"),
    "number": ("double", "Double", "Double"),
    "real": ("double", "Double", "Double"),
    "string": ("string", "String", "QString"),
    "str": ("string", "String", "QString"),
    "bool": ("bool", "Bool", "Bool"),
    "boolean": ("bool", "Bool", "Bool"),
}

GEOMETRY_TYPES = {
    "point": "Point",
    "line": "LineString",
    "linestring": "LineString",
    "polygon": "Polygon",
}


def _field_type_enum(type_name: str):
    normalized = type_name.strip().lower()
    if normalized not in FIELD_TYPES:
        raise QgisBackendError(
            f"Unsupported field type: {type_name}. Use one of: int, double, string, bool"
        )

    normalized_type, qvariant_name, qmetatype_name = FIELD_TYPES[normalized]
    try:
        from qgis.PyQt.QtCore import QVariant

        return getattr(QVariant, qvariant_name), normalized_type
    except Exception:
        from qgis.PyQt.QtCore import QMetaType

        return getattr(QMetaType.Type, qmetatype_name), normalized_type


def parse_field_specs(field_specs: Iterable[str]) -> list[dict]:
    """Parse repeated name:type field specifications."""
    parsed: list[dict] = []
    seen_names: set[str] = set()

    for spec in field_specs:
        name, separator, raw_type = spec.partition(":")
        if not separator or not name.strip() or not raw_type.strip():
            raise QgisBackendError(
                f"Invalid field specification: {spec}. Use name:type, e.g. name:string"
            )

        field_name = name.strip()
        if field_name in seen_names:
            raise QgisBackendError(f"Duplicate field name: {field_name}")

        field_type, normalized_type = _field_type_enum(raw_type)
        parsed.append(
            {
                "name": field_name,
                "meta_type": field_type,
                "type": normalized_type,
            }
        )
        seen_names.add(field_name)

    return parsed


def _all_layers():
    return list(project_mod.current_project().mapLayers().values())


def get_layer(identifier: str):
    """Resolve a layer by id or exact name."""
    project = project_mod.current_project()
    if identifier in project.mapLayers():
        return project.mapLayer(identifier)

    matches = [layer for layer in project.mapLayers().values() if layer.name() == identifier]
    if not matches:
        raise QgisBackendError(f"Layer not found: {identifier}")
    if len(matches) > 1:
        raise QgisBackendError(
            f"Layer name is ambiguous: {identifier}. Use the layer id instead."
        )
    return matches[0]


def _layer_type_name(layer) -> str:
    from qgis.core import QgsMapLayerType

    if layer.type() == QgsMapLayerType.VectorLayer:
        return "vector"
    if layer.type() == QgsMapLayerType.RasterLayer:
        return "raster"
    return "other"


def _field_descriptions(layer) -> list[dict]:
    descriptions = []
    for field in layer.fields():
        descriptions.append(
            {
                "name": field.name(),
                "type": field.typeName() or str(field.type()),
            }
        )
    return descriptions


def layer_summary(layer) -> dict:
    """Return a stable summary for a QGIS layer."""
    from qgis.core import QgsMapLayerType, QgsWkbTypes

    layer_type = _layer_type_name(layer)
    summary = {
        "id": layer.id(),
        "name": layer.name(),
        "type": layer_type,
        "provider": layer.providerType(),
        "source": layer.source(),
        "crs": layer.crs().authid() if layer.crs().isValid() else None,
    }

    if layer.type() == QgsMapLayerType.VectorLayer:
        summary.update(
            {
                "geometry_type": QgsWkbTypes.displayString(layer.wkbType()),
                "feature_count": int(layer.featureCount()),
                "fields": _field_descriptions(layer),
            }
        )
        labels = {"enabled": bool(layer.labelsEnabled())}
        labeling = layer.labeling()
        if labeling is not None and hasattr(labeling, "settings"):
            settings = labeling.settings()
            text_format = settings.format()
            buffer = text_format.buffer()
            labels.update(
                {
                    "field": settings.fieldName,
                    "font_size": text_format.size(),
                    "bold": text_format.font().bold(),
                    "placement": int(settings.placement),
                    "distance_mm": settings.dist,
                    "buffer": {
                        "enabled": buffer.enabled(),
                        "size_mm": buffer.size(),
                        "color": buffer.color().name(),
                    },
                }
            )
        summary["labels"] = labels

        from qgis.core import QgsCategorizedSymbolRenderer

        renderer = layer.renderer()
        if isinstance(renderer, QgsCategorizedSymbolRenderer):
            summary["categories"] = [
                {"value": str(category.value()), "label": category.label(), "visible": category.renderState()}
                for category in renderer.categories()
            ]
    else:
        summary.update(
            {
                "geometry_type": None,
                "feature_count": None,
                "fields": [],
            }
        )

    return summary


def list_layers() -> dict:
    """List all layers in the active project."""
    layers = sorted((layer_summary(layer) for layer in _all_layers()), key=lambda item: item["name"])
    return {"count": len(layers), "layers": layers}


def layer_info(identifier: str) -> dict:
    """Return detailed information for a single layer."""
    return layer_summary(get_layer(identifier))


def create_vector_layer(
    name: str,
    geometry: str,
    crs: str,
    field_specs: Iterable[str],
) -> dict:
    """Create a GeoPackage-backed vector layer and add it to the current project."""
    ensure_qgis_app()
    from qgis.core import (
        QgsCoordinateReferenceSystem,
        QgsField,
        QgsVectorFileWriter,
        QgsVectorLayer,
    )

    if any(layer.name() == name for layer in _all_layers()):
        raise QgisBackendError(f"Layer already exists: {name}")

    geometry_key = geometry.strip().lower()
    if geometry_key not in GEOMETRY_TYPES:
        raise QgisBackendError(
            f"Unsupported geometry type: {geometry}. Use point, linestring, or polygon."
        )

    crs_value = QgsCoordinateReferenceSystem(crs)
    if not crs_value.isValid():
        raise QgisBackendError(f"Invalid CRS: {crs}")

    fields = parse_field_specs(field_specs)
    project = project_mod.current_project()
    datastore_path = project_mod.default_datastore_path()

    memory_layer = QgsVectorLayer(f"{GEOMETRY_TYPES[geometry_key]}?crs={crs}", name, "memory")
    if not memory_layer.isValid():
        raise QgisBackendError("Failed to create the in-memory source layer")

    provider = memory_layer.dataProvider()
    provider.addAttributes([QgsField(field["name"], field["meta_type"]) for field in fields])
    memory_layer.updateFields()

    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if Path(datastore_path).exists():
        options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteLayer

    error_code, error_message, new_filename, new_layer = QgsVectorFileWriter.writeAsVectorFormatV3(
        memory_layer,
        datastore_path,
        project.transformContext(),
        options,
    )
    if error_code != QgsVectorFileWriter.NoError:
        raise QgisBackendError(error_message or f"Failed to write layer to {datastore_path}")

    stored_layer = QgsVectorLayer(
        f"{new_filename or datastore_path}|layername={new_layer or name}",
        name,
        "ogr",
    )
    if not stored_layer.isValid():
        raise QgisBackendError("Failed to reopen the GeoPackage-backed layer")

    project.addMapLayer(stored_layer)
    return layer_summary(stored_layer)


def remove_layer(identifier: str) -> dict:
    """Remove a layer from the active project."""
    project = project_mod.current_project()
    layer = get_layer(identifier)
    removed = layer_summary(layer)
    project.removeMapLayer(layer.id())
    return removed


def _base_symbol(layer):
    """Return a cloneable symbol regardless of the layer's current renderer."""
    renderer = layer.renderer()
    if renderer is None:
        return None
    if hasattr(renderer, "symbol"):
        symbol = renderer.symbol()
        if symbol is not None:
            return symbol.clone()
    # QgsCategorizedSymbolRenderer exposes categories without requiring a
    # QgsRenderContext.  Its symbols() method does require one in QGIS 3.34.
    if hasattr(renderer, "categories"):
        categories = renderer.categories()
        if categories:
            symbol = categories[0].symbol()
            if symbol is not None:
                return symbol.clone()
    if hasattr(renderer, "symbols"):
        symbols = renderer.symbols()
        if symbols:
            return symbols[0].clone()
    return None


def style_simple_marker(
    identifier: str,
    *,
    color: str,
    size: float,
    shape: str = "circle",
) -> dict:
    """Apply simple marker/fill styling to a vector layer."""
    ensure_qgis_app()
    from qgis.core import (
        QgsFillSymbol,
        QgsLineSymbol,
        QgsMapLayerType,
        QgsMarkerSymbol,
        QgsSingleSymbolRenderer,
        QgsWkbTypes,
    )

    layer = get_layer(identifier)
    if layer.type() != QgsMapLayerType.VectorLayer:
        raise QgisBackendError(f"Layer is not a vector layer: {identifier}")

    geometry_type = QgsWkbTypes.geometryType(layer.wkbType())
    if geometry_type == QgsWkbTypes.PointGeometry:
        symbol = QgsMarkerSymbol.createSimple({"name": shape, "color": color, "size": str(size)})
    elif geometry_type == QgsWkbTypes.PolygonGeometry:
        symbol = QgsFillSymbol.createSimple({"color": color, "outline_color": "#333333"})
    elif geometry_type == QgsWkbTypes.LineGeometry:
        symbol = QgsLineSymbol.createSimple({"line_color": color, "line_width": str(size)})
    else:
        raise QgisBackendError(f"Unsupported vector geometry for styling: {layer.wkbType()}")

    layer.setRenderer(QgsSingleSymbolRenderer(symbol))
    layer.triggerRepaint()
    summary = layer_summary(layer)
    summary.update({"style": "simple", "color": color, "size": size, "shape": shape})
    return summary


def style_graduated(
    identifier: str,
    *,
    field: str,
    classes: int = 5,
    ramp: str = "red",
) -> dict:
    """Apply graduated symbology to a vector layer."""
    ensure_qgis_app()
    from qgis.PyQt.QtGui import QColor
    from qgis.core import QgsGraduatedSymbolRenderer, QgsRendererRange

    layer = get_layer(identifier)
    if layer.fields().indexFromName(field) < 0:
        raise QgisBackendError(f"Field not found on {identifier}: {field}")
    if classes < 1:
        raise QgisBackendError("classes must be >= 1")

    values = []
    for feature in layer.getFeatures():
        value = feature[field]
        if value is not None:
            try:
                values.append(float(value))
            except (TypeError, ValueError):
                pass
    if not values:
        raise QgisBackendError(f"No numeric values found for field: {field}")

    min_value = min(values)
    max_value = max(values)
    if min_value == max_value:
        max_value = min_value + 1.0

    start, end = _ramp_colors(ramp)
    base_symbol = _base_symbol(layer)
    if base_symbol is None:
        raise QgisBackendError(f"Layer has no base symbol: {identifier}")

    ranges = []
    step = (max_value - min_value) / classes
    for index in range(classes):
        lower = min_value + index * step
        upper = max_value if index == classes - 1 else min_value + (index + 1) * step
        symbol = base_symbol.clone()
        symbol.setColor(_interpolate_color(start, end, index / max(classes - 1, 1)))
        ranges.append(QgsRendererRange(lower, upper, symbol, f"{lower:g} - {upper:g}"))

    renderer = QgsGraduatedSymbolRenderer(field, ranges)
    renderer.setMode(QgsGraduatedSymbolRenderer.EqualInterval)
    layer.setRenderer(renderer)
    layer.triggerRepaint()
    summary = layer_summary(layer)
    summary.update({"style": "graduated", "field": field, "classes": classes, "ramp": ramp})
    return summary


def style_categorized(
    identifier: str,
    *,
    field: str,
    ramp: str = "red-yellow-green",
) -> dict:
    """Apply categorized symbology to a vector layer."""
    ensure_qgis_app()
    from qgis.core import QgsCategorizedSymbolRenderer, QgsRendererCategory

    layer = get_layer(identifier)
    if layer.fields().indexFromName(field) < 0:
        raise QgisBackendError(f"Field not found on {identifier}: {field}")

    values = sorted({str(feature[field]) for feature in layer.getFeatures() if feature[field] is not None})
    if not values:
        raise QgisBackendError(f"No category values found for field: {field}")

    start, end = _ramp_colors(ramp)
    base_symbol = _base_symbol(layer)
    if base_symbol is None:
        raise QgisBackendError(f"Layer has no base symbol: {identifier}")

    categories = []
    for index, value in enumerate(values):
        symbol = base_symbol.clone()
        symbol.setColor(_interpolate_color(start, end, index / max(len(values) - 1, 1)))
        categories.append(QgsRendererCategory(value, symbol, value))

    layer.setRenderer(QgsCategorizedSymbolRenderer(field, categories))
    layer.triggerRepaint()
    summary = layer_summary(layer)
    summary.update({"style": "categorized", "field": field, "categories": values, "ramp": ramp})
    return summary


def label_simple(
    identifier: str,
    *,
    field: str,
    font_size: float = 10,
    bold: bool = False,
    placement: str = "",
    distance: float | None = None,
) -> dict:
    """Enable simple labels for a vector layer."""
    ensure_qgis_app()
    from qgis.core import QgsPalLayerSettings, QgsTextFormat, QgsUnitTypes, QgsVectorLayerSimpleLabeling
    from qgis.PyQt.QtGui import QFont

    layer = get_layer(identifier)
    if layer.fields().indexFromName(field) < 0:
        raise QgisBackendError(f"Field not found on {identifier}: {field}")

    text_format = QgsTextFormat()
    font = QFont()
    font.setBold(bool(bold))
    text_format.setFont(font)
    text_format.setSize(float(font_size))

    settings = QgsPalLayerSettings()
    settings.fieldName = field
    settings.enabled = True
    settings.setFormat(text_format)
    normalized_placement = placement.strip().lower().replace("-", "_") if placement else ""
    placement_map = {
        "around_point": "AroundPoint",
        "over_point": "OverPoint",
        "line": "Line",
        "parallel": "Line",
        "curved": "Curved",
        "horizontal": "Horizontal",
        "free": "Free",
        "perimeter": "OrderedPositionsAroundPoint",
    }
    if normalized_placement:
        enum_name = placement_map.get(normalized_placement)
        if not enum_name or not hasattr(QgsPalLayerSettings, enum_name):
            raise QgisBackendError(
                "Unsupported label placement: "
                f"{placement}. Use one of: around-point, over-point, line, curved, horizontal, free"
            )
        settings.placement = getattr(QgsPalLayerSettings, enum_name)
    if distance is not None:
        settings.dist = float(distance)
        if hasattr(settings, "distUnits"):
            settings.distUnits = QgsUnitTypes.RenderMillimeters

    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)
    layer.triggerRepaint()
    summary = layer_summary(layer)
    summary.update(
        {
            "labels": {
                "field": field,
                "font_size": font_size,
                "bold": bool(bold),
                "placement": normalized_placement or None,
                "distance_mm": distance,
            }
        }
    )
    return summary


def label_buffer(
    identifier: str,
    *,
    size: float,
    color: str = "white",
    enabled: bool = True,
) -> dict:
    """Configure the text buffer for an already-labelled vector layer."""
    ensure_qgis_app()
    from qgis.PyQt.QtGui import QColor
    from qgis.core import QgsTextBufferSettings, QgsUnitTypes, QgsVectorLayerSimpleLabeling

    layer = get_layer(identifier)
    labeling = layer.labeling()
    if labeling is None or not hasattr(labeling, "settings"):
        raise QgisBackendError(f"Layer has no simple labels configured: {identifier}")
    settings = labeling.settings()
    text_format = settings.format()
    buffer = QgsTextBufferSettings()
    buffer.setEnabled(bool(enabled))
    buffer.setSize(float(size))
    buffer.setSizeUnit(QgsUnitTypes.RenderMillimeters)
    qcolor = QColor(color)
    if not qcolor.isValid():
        components = [part.strip() for part in color.split(",")]
        if len(components) == 3:
            try:
                qcolor = QColor(*(int(part) for part in components))
            except ValueError:
                pass
    if not qcolor.isValid():
        raise QgisBackendError(f"Invalid buffer color: {color}. Use a color name, #RRGGBB, or R,G,B.")
    buffer.setColor(qcolor)
    text_format.setBuffer(buffer)
    settings.setFormat(text_format)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)
    layer.triggerRepaint()
    summary = layer_summary(layer)
    summary.update({"label_buffer": {"enabled": bool(enabled), "size_mm": size, "color": qcolor.name()}})
    return summary


def category_visibility(identifier: str, *, value: str, visible: bool) -> dict:
    """Toggle one category's rendering state in a categorized vector layer."""
    ensure_qgis_app()
    from qgis.core import QgsCategorizedSymbolRenderer

    layer = get_layer(identifier)
    renderer = layer.renderer()
    if not isinstance(renderer, QgsCategorizedSymbolRenderer):
        raise QgisBackendError(f"Layer is not using categorized symbology: {identifier}")
    for index, category in enumerate(renderer.categories()):
        if str(category.value()) == str(value):
            renderer.updateCategoryRenderState(index, bool(visible))
            layer.setRenderer(renderer)
            layer.triggerRepaint()
            summary = layer_summary(layer)
            summary.update({"category_visibility": {"value": str(value), "visible": bool(visible)}})
            return summary
    raise QgisBackendError(f"Category value not found on {identifier}: {value}")


def _ramp_colors(name: str):
    from qgis.PyQt.QtGui import QColor

    normalized = name.strip().lower().replace("_", "-")
    ramps = {
        "red": (QColor(255, 230, 230), QColor(180, 0, 0)),
        "reds": (QColor(255, 230, 230), QColor(180, 0, 0)),
        "yellow-red": (QColor(255, 255, 128), QColor(180, 0, 0)),
        "light-yellow-dark-red": (QColor(255, 255, 128), QColor(120, 0, 0)),
        "blue-red": (QColor(49, 130, 189), QColor(203, 24, 29)),
        "green-red": (QColor(0, 150, 0), QColor(220, 0, 0)),
        "red-yellow-green": (QColor(220, 0, 0), QColor(0, 150, 0)),
        "rdylgn": (QColor(220, 0, 0), QColor(0, 150, 0)),
        # ColorBrewer Spectral endpoints. The categorized renderer interpolates
        # the requested number of classes between these opposing colors.
        "spectral": (QColor(158, 1, 66), QColor(94, 79, 162)),
    }
    if normalized not in ramps:
        raise QgisBackendError(
            f"Unsupported color ramp: {name}. Use one of: {', '.join(sorted(ramps))}"
        )
    return ramps[normalized]


def _interpolate_color(start, end, fraction: float):
    from qgis.PyQt.QtGui import QColor

    fraction = max(0.0, min(1.0, float(fraction)))
    return QColor(
        round(start.red() + (end.red() - start.red()) * fraction),
        round(start.green() + (end.green() - start.green()) * fraction),
        round(start.blue() + (end.blue() - start.blue()) * fraction),
        255,
    )
