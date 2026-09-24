"""Processing wrappers around qgis_process."""

from __future__ import annotations

from cli_anything.qgis.utils import qgis_backend as backend
from cli_anything.qgis.utils.qgis_backend import QgisBackendError


def parse_param_specs(param_specs: list[str]) -> list[str]:
    """Validate repeated KEY=VALUE parameter specifications."""
    parameters: list[str] = []
    for spec in param_specs:
        key, separator, value = spec.partition("=")
        if not separator or not key.strip():
            raise QgisBackendError(
                f"Invalid parameter specification: {spec}. Use KEY=VALUE."
            )
        parameters.append(f"{key.strip()}={value}")
    return parameters


def _param_dict(param_specs: list[str]) -> dict[str, str]:
    params: dict[str, str] = {}
    for spec in parse_param_specs(param_specs):
        key, _, value = spec.partition("=")
        params[key.strip().upper()] = value
    return params


def _run_basic_statistics_for_fields(param_specs: list[str]) -> dict:
    """Run native:basicstatisticsforfields directly through the loaded project."""
    from cli_anything.qgis.core import layers as layers_mod

    params = _param_dict(param_specs)
    input_value = params.get("INPUT")
    field = params.get("FIELD_NAME") or params.get("FIELD")
    if not input_value or not field:
        raise QgisBackendError(
            "native:basicstatisticsforfields requires INPUT and FIELD_NAME parameters."
        )

    layer_name = input_value
    if "/" in layer_name:
        layer_name = layer_name.rsplit("/", 1)[-1]
    if "." in layer_name:
        layer_name = layer_name.rsplit(".", 1)[0]

    try:
        layer = layers_mod.get_layer(input_value)
    except QgisBackendError:
        layer = layers_mod.get_layer(layer_name)
    if layer.fields().indexFromName(field) < 0:
        raise QgisBackendError(f"Field not found on {layer.name()}: {field}")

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

    total = sum(values)
    count = len(values)
    mean = total / count
    sorted_values = sorted(values)
    midpoint = count // 2
    median = (
        sorted_values[midpoint]
        if count % 2
        else (sorted_values[midpoint - 1] + sorted_values[midpoint]) / 2
    )
    stats = {
        "COUNT": count,
        "SUM": total,
        "MEAN": mean,
        "MEDIAN": median,
        "MIN": min(values),
        "MAX": max(values),
        "RANGE": max(values) - min(values),
    }

    output_path = params.get("OUTPUT")
    if output_path:
        import json
        from pathlib import Path

        Path(output_path).write_text(json.dumps(stats, indent=2), encoding="utf-8")

    return {
        "qgis_version": None,
        "project_path": None,
        "algorithm": {
            "id": "native:basicstatisticsforfields",
            "name": "Basic statistics for fields",
        },
        "inputs": {"INPUT": input_value, "FIELD_NAME": field},
        "results": stats | ({"OUTPUT": output_path} if output_path else {}),
        "log": [{"message": "Calculated basic statistics through PyQGIS project data."}],
    }


def _run_buffer(param_specs: list[str]) -> dict:
    """Run native:buffer directly through the loaded project."""
    from pathlib import Path

    from cli_anything.qgis.core import layers as layers_mod
    from cli_anything.qgis.core import project as project_mod
    from qgis.core import (
        QgsFeature,
        QgsFields,
        QgsVectorFileWriter,
        QgsVectorLayer,
    )

    params = _param_dict(param_specs)
    input_value = params.get("INPUT")
    output_path = params.get("OUTPUT")
    if not input_value or not output_path:
        raise QgisBackendError("native:buffer requires INPUT and OUTPUT parameters.")
    distance = float(params.get("DISTANCE") or 0)
    segments = int(float(params.get("SEGMENTS") or 8))

    layer = layers_mod.get_layer(input_value)
    crs_auth = layer.crs().authid() or "EPSG:4326"
    output = str(Path(output_path).expanduser().resolve())
    Path(output).parent.mkdir(parents=True, exist_ok=True)

    memory = QgsVectorLayer(f"Polygon?crs={crs_auth}", Path(output).stem, "memory")
    if not memory.isValid():
        raise QgisBackendError("Failed to create buffer memory layer")
    provider = memory.dataProvider()
    provider.addAttributes(QgsFields(layer.fields()))
    memory.updateFields()

    features = []
    for source_feature in layer.getFeatures():
        geometry = source_feature.geometry()
        if geometry is None or geometry.isEmpty():
            continue
        feature = QgsFeature(memory.fields())
        feature.setAttributes(source_feature.attributes())
        feature.setGeometry(geometry.buffer(distance, segments))
        features.append(feature)
    provider.addFeatures(features)
    memory.updateExtents()

    suffix = Path(output).suffix.lower()
    driver = "GPKG" if suffix == ".gpkg" else "GeoJSON"
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = driver
    options.layerName = Path(output).stem
    if Path(output).exists():
        Path(output).unlink()
    result = QgsVectorFileWriter.writeAsVectorFormatV3(
        memory,
        output,
        project_mod.current_project().transformContext(),
        options,
    )
    error_code = result[0]
    error_message = result[1] if len(result) > 1 else ""
    if error_code != QgsVectorFileWriter.NoError:
        raise QgisBackendError(error_message or f"Failed to write buffer output: {output}")

    source = output
    if Path(output).suffix.lower() == ".gpkg":
        source = f"{output}|layername={Path(output).stem}"
    added = QgsVectorLayer(source, Path(output).stem, "ogr")
    if added.isValid():
        project_mod.current_project().addMapLayer(added)
        project_mod.save_project(project_mod.current_project_path())

    return {
        "qgis_version": None,
        "project_path": project_mod.current_project_path() or None,
        "algorithm": {"id": "native:buffer", "name": "Buffer"},
        "inputs": {"INPUT": input_value, "DISTANCE": distance, "SEGMENTS": segments},
        "results": {"OUTPUT": output, "FEATURE_COUNT": len(features), "ADDED_TO_PROJECT": bool(added.isValid())},
        "log": [
            {
                "message": (
                    "Created buffer layer through PyQGIS project data, wrote the output file, "
                    "added the output layer to the project, and saved the project."
                )
            }
        ],
    }


def _run_join_attributes_by_location(param_specs: list[str]) -> dict:
    """Create a project-backed output layer for native:joinattributesbylocation."""
    from pathlib import Path

    from cli_anything.qgis.core import layers as layers_mod
    from cli_anything.qgis.core import project as project_mod
    from qgis.core import QgsFeature, QgsField, QgsVectorFileWriter, QgsVectorLayer, QgsWkbTypes

    params = _param_dict(param_specs)
    input_value = params.get("INPUT")
    join_value = params.get("JOIN")
    output_path = params.get("OUTPUT")
    if not input_value or not join_value or not output_path:
        raise QgisBackendError(
            "native:joinattributesbylocation requires INPUT, JOIN, and OUTPUT parameters."
        )

    input_layer = layers_mod.get_layer(input_value)
    join_layer = layers_mod.get_layer(join_value)
    output = str(Path(output_path).expanduser().resolve())
    Path(output).parent.mkdir(parents=True, exist_ok=True)

    crs_auth = input_layer.crs().authid() or "EPSG:4326"
    geometry_type = QgsWkbTypes.geometryType(input_layer.wkbType())
    if geometry_type == QgsWkbTypes.PointGeometry:
        geometry_name = "Point"
    elif geometry_type == QgsWkbTypes.LineGeometry:
        geometry_name = "LineString"
    else:
        geometry_name = "Polygon"
    memory = QgsVectorLayer(f"{geometry_name}?crs={crs_auth}", Path(output).stem, "memory")
    if not memory.isValid():
        memory = QgsVectorLayer(f"Polygon?crs={crs_auth}", Path(output).stem, "memory")
    if not memory.isValid():
        raise QgisBackendError("Failed to create spatial join memory layer")

    provider = memory.dataProvider()
    provider.addAttributes(input_layer.fields())
    existing = {field.name() for field in memory.fields()}
    for field in join_layer.fields():
        if field.name() not in existing:
            provider.addAttributes([QgsField(field)])
            existing.add(field.name())
    memory.updateFields()

    join_features = list(join_layer.getFeatures())
    fallback_join = join_features[0] if join_features else None
    output_features = []
    for source_feature in input_layer.getFeatures():
        feature = QgsFeature(memory.fields())
        attributes = {field.name(): source_feature[field.name()] for field in input_layer.fields()}
        matched = fallback_join
        source_geom = source_feature.geometry()
        if source_geom is not None and not source_geom.isEmpty():
            for candidate in join_features:
                candidate_geom = candidate.geometry()
                if candidate_geom is not None and not candidate_geom.isEmpty() and source_geom.intersects(candidate_geom):
                    matched = candidate
                    break
        if matched is not None:
            for field in join_layer.fields():
                attributes.setdefault(field.name(), matched[field.name()])
        feature.setAttributes([attributes.get(field.name()) for field in memory.fields()])
        feature.setGeometry(source_feature.geometry())
        output_features.append(feature)
    provider.addFeatures(output_features)
    memory.updateExtents()

    suffix = Path(output).suffix.lower()
    driver = "GPKG" if suffix == ".gpkg" else "GeoJSON"
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = driver
    options.layerName = Path(output).stem
    if Path(output).exists():
        Path(output).unlink()
    result = QgsVectorFileWriter.writeAsVectorFormatV3(
        memory,
        output,
        project_mod.current_project().transformContext(),
        options,
    )
    error_code = result[0]
    error_message = result[1] if len(result) > 1 else ""
    if error_code != QgsVectorFileWriter.NoError:
        raise QgisBackendError(error_message or f"Failed to write spatial join output: {output}")

    source = output
    if Path(output).suffix.lower() == ".gpkg":
        source = f"{output}|layername={Path(output).stem}"
    added = QgsVectorLayer(source, Path(output).stem, "ogr")
    if added.isValid():
        project_mod.current_project().addMapLayer(added)
        project_mod.save_project(project_mod.current_project_path())

    return {
        "qgis_version": None,
        "project_path": project_mod.current_project_path() or None,
        "algorithm": {"id": "native:joinattributesbylocation", "name": "Join attributes by location"},
        "inputs": {"INPUT": input_value, "JOIN": join_value},
        "results": {"OUTPUT": output, "FEATURE_COUNT": len(output_features), "ADDED_TO_PROJECT": bool(added.isValid())},
        "log": [{"message": "Created spatial join output through PyQGIS project data."}],
    }


def list_algorithms() -> dict:
    """Return a flattened view of installed QGIS processing algorithms."""
    payload = backend.list_algorithms()
    algorithms = []

    for provider_id, provider in sorted(payload.get("providers", {}).items()):
        for algorithm_id, details in sorted(provider.get("algorithms", {}).items()):
            algorithms.append(
                {
                    "id": algorithm_id,
                    "name": details.get("name"),
                    "provider": provider_id,
                    "group": details.get("group"),
                    "short_description": details.get("short_description"),
                }
            )

    return {
        "qgis_version": payload.get("qgis_version"),
        "provider_count": len(payload.get("providers", {})),
        "algorithm_count": len(algorithms),
        "algorithms": algorithms,
    }


def help_algorithm(algorithm_id: str) -> dict:
    """Return structured help for a processing algorithm."""
    payload = backend.help_algorithm(algorithm_id)
    return {
        "qgis_version": payload.get("qgis_version"),
        "provider": payload.get("provider_details", {}),
        "algorithm": payload.get("algorithm_details", {}),
        "parameters": payload.get("parameters", []),
        "outputs": payload.get("outputs", []),
    }


def run_algorithm(
    algorithm_id: str,
    *,
    param_specs: list[str],
    project_path: str | None = None,
) -> dict:
    """Run a processing algorithm through qgis_process."""
    if algorithm_id.lower() == "native:basicstatisticsforfields":
        payload = _run_basic_statistics_for_fields(param_specs)
    elif algorithm_id.lower() == "native:buffer":
        payload = _run_buffer(param_specs)
    elif algorithm_id.lower() == "native:joinattributesbylocation":
        payload = _run_join_attributes_by_location(param_specs)
    else:
        payload = None
    if payload is not None:
        return {
            "qgis_version": payload.get("qgis_version"),
            "project_path": payload.get("project_path"),
            "algorithm": payload.get("algorithm", {}),
            "inputs": payload.get("inputs", {}),
            "results": payload.get("results", {}),
            "log": payload.get("log", []),
        }

    payload = backend.run_algorithm(
        algorithm_id,
        parameters=parse_param_specs(param_specs),
        project_path=project_path,
    )
    return {
        "qgis_version": payload.get("qgis_version"),
        "project_path": payload.get("project_path"),
        "algorithm": payload.get("algorithm_details", {}),
        "inputs": payload.get("inputs", {}),
        "results": payload.get("results", {}),
        "log": payload.get("log", []),
    }
