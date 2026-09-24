"""Generate diverse Godot and QGIS seed manifests for the GMQ overlay."""

from __future__ import annotations

import json
import math
import argparse
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape


ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "cache"


GODOT_TOPICS = [
    ("platformer-hub", "2D platformer hub", ["Player", "MovingPlatform", "CoinCounter", "ExitDoor"], ["player.gd", "platform.gd"]),
    ("inventory-menu", "inventory menu UI", ["InventoryPanel", "ItemGrid", "Tooltip", "UseButton"], ["inventory.gd", "item_slot.gd"]),
    ("dialogue-scene", "branching dialogue scene", ["DialogueBox", "Portrait", "ChoiceList", "NameLabel"], ["dialogue_controller.gd"]),
    ("tower-defense", "tower defense prototype", ["Path2D", "TowerSlots", "EnemySpawner", "WaveLabel"], ["enemy_spawner.gd", "tower.gd"]),
    ("puzzle-grid", "tile puzzle board", ["Board", "Tile_A", "Tile_B", "MoveCounter"], ["puzzle_board.gd"]),
    ("settings-screen", "settings/options screen", ["SettingsPanel", "VolumeSlider", "FullscreenCheck", "BackButton"], ["settings_menu.gd"]),
    ("shop-interface", "in-game shop interface", ["ShopPanel", "CurrencyLabel", "BuyButton", "PreviewSprite"], ["shop.gd"]),
    ("space-shooter", "space shooter level", ["Ship", "AsteroidField", "ScoreLabel", "LaserSpawn"], ["ship_controller.gd"]),
    ("quest-journal", "quest journal UI", ["QuestList", "QuestDetails", "ProgressBar", "TrackButton"], ["quest_journal.gd"]),
    ("rhythm-lane", "rhythm lane prototype", ["NoteLane", "BeatMarker", "ComboLabel", "HitZone"], ["rhythm_lane.gd"]),
    ("farm-sim", "farm simulation scene", ["CropField", "WaterMeter", "DayLabel", "ToolSelector"], ["crop_field.gd"]),
    ("minimap-demo", "minimap HUD demo", ["WorldMap", "MiniMap", "PlayerMarker", "ZoomButton"], ["minimap.gd"]),
    ("card-battle", "card battle hand UI", ["HandArea", "Card_1", "ManaLabel", "EndTurnButton"], ["card_hand.gd"]),
    ("physics-sandbox", "physics sandbox scene", ["RigidBox", "GravitySlider", "ResetButton", "Floor"], ["sandbox.gd"]),
    ("visual-novel", "visual novel layout", ["Background", "CharacterLeft", "CharacterRight", "TextBox"], ["novel_scene.gd"]),
    ("skill-tree", "skill tree UI", ["SkillRoot", "SkillNode_A", "SkillNode_B", "UnlockButton"], ["skill_tree.gd"]),
    ("audio-mixer", "audio mixer panel", ["MusicBusSlider", "SfxBusSlider", "MuteToggle", "ApplyButton"], ["audio_mixer.gd"]),
    ("level-select", "level select map", ["LevelButton_1", "LevelButton_2", "StarCounter", "PreviewPanel"], ["level_select.gd"]),
    ("npc-schedule", "NPC schedule planner", ["ScheduleTable", "TimeLabel", "NpcMarker", "RouteLine"], ["npc_schedule.gd"]),
    ("crafting-bench", "crafting bench UI", ["RecipeList", "IngredientSlots", "CraftButton", "ResultPreview"], ["crafting.gd"]),
]


QGIS_TOPICS = [
    ("city-transit", "City transit planning", "point", ["stations", "routes"], ["station_name", "ridership"]),
    ("watershed", "Watershed monitoring", "polygon", ["basins", "gauges"], ["basin_name", "risk"]),
    ("wildfire-risk", "Wildfire risk zones", "polygon", ["risk_zones", "lookouts"], ["zone", "severity"]),
    ("coastal-assets", "Coastal infrastructure", "point", ["assets", "shoreline"], ["asset", "condition"]),
    ("school-districts", "School district map", "polygon", ["districts", "campuses"], ["district", "students"]),
    ("bike-network", "Bike network audit", "linestring", ["bike_routes", "repair_points"], ["route", "priority"]),
    ("parks-access", "Parks access analysis", "point", ["parks", "neighborhoods"], ["park_name", "amenity"]),
    ("flood-response", "Flood response zones", "polygon", ["flood_zones", "shelters"], ["zone", "status"]),
    ("retail-sites", "Retail site selection", "point", ["candidate_sites", "trade_areas"], ["site", "score"]),
    ("heritage-map", "Heritage landmarks", "point", ["landmarks", "district_boundary"], ["landmark", "era"]),
    ("energy-grid", "Energy grid overview", "linestring", ["feeders", "substations"], ["feeder", "load"]),
    ("airport-noise", "Airport noise contours", "polygon", ["noise_contours", "sensors"], ["contour", "db"]),
    ("trail-system", "Trail system map", "linestring", ["trails", "trailheads"], ["trail", "difficulty"]),
    ("public-health", "Public health clinics", "point", ["clinics", "service_areas"], ["clinic", "capacity"]),
    ("zoning-review", "Zoning review", "polygon", ["parcels", "zoning"], ["parcel_id", "zone"]),
    ("rail-freight", "Rail freight corridor", "linestring", ["rail_lines", "yards"], ["line", "tonnage"]),
    ("marine-habitat", "Marine habitat survey", "polygon", ["habitats", "sample_sites"], ["habitat", "quality"]),
    ("emergency-calls", "Emergency call hotspots", "point", ["incidents", "precincts"], ["incident", "priority"]),
    ("agriculture", "Agricultural parcels", "polygon", ["fields", "wells"], ["crop", "irrigation"]),
    ("snow-removal", "Snow removal routes", "linestring", ["plow_routes", "depots"], ["route", "shift"]),
]


@dataclass(frozen=True)
class QGISLayerSpec:
    name: str
    geometry: str
    fields: list[str]
    color: str
    symbol: str


QGIS_COLORS = [
    "228,26,28,255",
    "55,126,184,255",
    "77,175,74,255",
    "152,78,163,255",
    "255,127,0,255",
    "166,86,40,255",
    "247,129,191,255",
    "153,153,153,255",
]

QGIS_POINT_SYMBOLS = ["circle", "square", "triangle", "diamond", "star"]


def _secondary_geometry(primary: str) -> str:
    if primary == "polygon":
        return "point"
    if primary == "linestring":
        return "point"
    return "linestring"


def _context_layer_name(slug: str) -> str:
    return f"{slug.replace('-', '_')}_context"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _tar_dir(source_dir: Path, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output_path, "w:gz") as tar:
        for path in sorted(source_dir.rglob("*")):
            tar.add(path, arcname=path.relative_to(source_dir), recursive=False)


def _godot_scene(topic: str, title: str, nodes: list[str], scripts: list[str], idx: int) -> str:
    lines = ["[gd_scene load_steps=2 format=2]", ""]
    lines.append(f'[ext_resource path="res://scripts/{scripts[0]}" type="Script" id=1]')
    lines.append("")
    lines.append(f'[node name="{nodes[0]}" type="Node2D"]')
    lines.append("script = ExtResource( 1 )")
    lines.append(f'position = Vector2( {80 + idx * 3}, {90 + idx * 2} )')
    for offset, node in enumerate(nodes[1:], start=1):
        node_type = "Label" if any(token in node.lower() for token in ["label", "counter", "button", "list", "panel", "slider", "toggle"]) else "Node2D"
        lines.append("")
        lines.append(f'[node name="{node}" type="{node_type}" parent="."]')
        lines.append(f'position = Vector2( {120 + offset * 90}, {80 + offset * 45} )')
        if node_type == "Label":
            lines.append(f'text = "{node.replace("_", " ")}"')
    return "\n".join(lines) + "\n"


def generate_godot_seeds() -> list[dict]:
    out_dir = CACHE / "godot_seeds"
    resources = out_dir / "resources"
    resources.mkdir(parents=True, exist_ok=True)
    manifest: list[dict] = []
    for idx, (slug, title, nodes, scripts) in enumerate(GODOT_TOPICS, start=1):
        seed_id = f"godot_{slug.replace('-', '_')}_{idx:02d}"
        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / seed_id
            _write(
                project / "project.godot",
                (
                    "; Engine configuration file.\n\n"
                    "[application]\n"
                    f'config/name="{title}"\n'
                    'run/main_scene="res://scenes/Main.tscn"\n\n'
                    "[display]\n"
                    "window/size/width=960\n"
                    "window/size/height=540\n"
                ),
            )
            _write(project / "scenes" / "Main.tscn", _godot_scene(slug, title, nodes, scripts, idx))
            for script in scripts:
                class_name = Path(script).stem.title().replace("_", "")
                _write(
                    project / "scripts" / script,
                    (
                        "extends Node\n\n"
                        f"# Seed topic: {title}\n"
                        f"var seed_label = \"{title}\"\n"
                        f"var important_nodes = PoolStringArray({json.dumps(nodes)})\n\n"
                        "func _ready():\n"
                        "\tprint(seed_label)\n"
                    ),
                )
            _write(
                project / "README_seed.md",
                f"# {title}\n\nCore nodes: {', '.join(nodes)}.\nScripts: {', '.join(scripts)}.\n",
            )
            archive = resources / f"{seed_id}.tgz"
            _tar_dir(project, archive)
        manifest.append(
            {
                "seed_id": seed_id,
                "local_path": str(archive),
                "format": "tgz",
                "file_size": archive.stat().st_size,
                "downloaded": True,
                "tags": ["godot", "overlay", "game-project", slug],
                "metadata": {
                    "project_name": title,
                    "seed_summary": f"Godot 3 project for {title} with main scene and scripts.",
                    "scene_files": ["scenes/Main.tscn"],
                    "script_files": [f"scripts/{s}" for s in scripts],
                    "key_nodes": nodes,
                    "likely_task_focus": [
                        "scene tree edits",
                        "inspector property changes",
                        "script edits",
                        "project metadata",
                    ],
                },
            }
        )
    _write(out_dir / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def _geojson_feature_collection(name: str, geometry: str, fields: list[str], idx: int, layer_idx: int = 0) -> dict:
    features = []
    count = 5 if geometry == "point" else 4
    base_x = -122.45 + (idx * 0.032) + (layer_idx * 0.006)
    base_y = 37.70 + (idx * 0.017) + (layer_idx * 0.005)
    for i in range(count):
        x = base_x + (i * 0.012)
        y = base_y + ((i % 3) * 0.01) + (i * 0.002)
        props = {
            fields[0]: f"{name}_{i+1}",
            fields[1]: (idx + i + layer_idx) * 3,
            "status": ["planned", "active", "review", "priority", "watch"][i % 5],
        }
        if geometry == "point":
            geom = {"type": "Point", "coordinates": [x, y]}
        elif geometry == "linestring":
            geom = {
                "type": "LineString",
                "coordinates": [
                    [x, y],
                    [x + 0.013, y + 0.011],
                    [x + 0.028, y + 0.015],
                    [x + 0.041, y + 0.024],
                ],
            }
        else:
            geom = {
                "type": "Polygon",
                "coordinates": [
                    [
                        [x, y],
                        [x + 0.022, y + 0.002],
                        [x + 0.019, y + 0.018],
                        [x - 0.004, y + 0.015],
                        [x, y],
                    ]
                ],
            }
        features.append({"type": "Feature", "properties": props, "geometry": geom})
    return {"type": "FeatureCollection", "name": name, "features": features}


def _context_feature_collection(name: str, extent: tuple[float, float, float, float], fields: list[str]) -> dict:
    xmin, ymin, xmax, ymax = extent
    width = xmax - xmin
    height = ymax - ymin
    # Divide the data envelope into visible planning zones so an opened map is not
    # a white canvas with a few small features.
    zones = [
        ("northwest", xmin, ymin + height * 0.48, xmin + width * 0.55, ymax),
        ("southeast", xmin + width * 0.40, ymin, xmax, ymin + height * 0.56),
    ]
    features = []
    for idx, (zone, x0, y0, x1, y1) in enumerate(zones, start=1):
        features.append(
            {
                "type": "Feature",
                "properties": {
                    fields[0]: f"{name}_{zone}",
                    fields[1]: idx * 10,
                    "status": "context",
                    "zone": zone,
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]],
                },
            }
        )
    return {"type": "FeatureCollection", "name": name, "features": features}


def _collect_extent(collections: list[dict]) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []

    def visit(coords):
        if isinstance(coords, list) and len(coords) >= 2 and all(isinstance(v, (int, float)) for v in coords[:2]):
            xs.append(float(coords[0]))
            ys.append(float(coords[1]))
            return
        if isinstance(coords, list):
            for child in coords:
                visit(child)

    for collection in collections:
        for feature in collection.get("features", []):
            visit(feature.get("geometry", {}).get("coordinates"))
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    pad_x = max((xmax - xmin) * 0.18, 0.01)
    pad_y = max((ymax - ymin) * 0.18, 0.01)
    return (xmin - pad_x, ymin - pad_y, xmax + pad_x, ymax + pad_y)


def _extent_text(extent: tuple[float, float, float, float]) -> str:
    return ",".join(f"{value:.6f}" for value in extent)


def _geometry_qgis_type(geometry: str) -> str:
    return {
        "point": "Point",
        "linestring": "LineString",
        "polygon": "Polygon",
    }.get(geometry, "Point")


def _qgis_renderer_xml(spec: QGISLayerSpec, field: str) -> str:
    if spec.geometry == "polygon":
        if spec.name.endswith("_context"):
            return f"""
      <renderer-v2 type="singleSymbol">
        <symbols><symbol name="0" type="fill" alpha="0.45"><layer class="SimpleFill"><Option type="Map"><Option name="color" value="198,219,239,145"/><Option name="outline_color" value="107,174,214,255"/><Option name="outline_width" value="0.45"/></Option></layer></symbol></symbols>
      </renderer-v2>"""
        return f"""
      <renderer-v2 type="singleSymbol">
        <symbols><symbol name="0" type="fill" alpha="0.65"><layer class="SimpleFill"><Option type="Map"><Option name="color" value="{spec.color}"/><Option name="outline_color" value="45,45,45,255"/><Option name="outline_width" value="0.55"/></Option></layer></symbol></symbols>
      </renderer-v2>"""
    if spec.geometry == "linestring":
        return f"""
      <renderer-v2 type="singleSymbol">
        <symbols><symbol name="0" type="line"><layer class="SimpleLine"><Option type="Map"><Option name="line_color" value="{spec.color}"/><Option name="line_width" value="1.8"/></Option></layer></symbol></symbols>
      </renderer-v2>"""
    return f"""
      <renderer-v2 type="categorizedSymbol" attr="status">
        <categories>
          <category render="true" symbol="0" value="planned" label="planned"/>
          <category render="true" symbol="1" value="active" label="active"/>
          <category render="true" symbol="2" value="priority" label="priority"/>
        </categories>
        <symbols>
          <symbol name="0" type="marker"><layer class="SimpleMarker"><Option type="Map"><Option name="color" value="{spec.color}"/><Option name="outline_color" value="20,20,20,255"/><Option name="name" value="{spec.symbol}"/><Option name="size" value="6.0"/></Option></layer></symbol>
          <symbol name="1" type="marker"><layer class="SimpleMarker"><Option type="Map"><Option name="color" value="35,139,69,255"/><Option name="outline_color" value="20,20,20,255"/><Option name="name" value="circle"/><Option name="size" value="6.8"/></Option></layer></symbol>
          <symbol name="2" type="marker"><layer class="SimpleMarker"><Option type="Map"><Option name="color" value="203,24,29,255"/><Option name="outline_color" value="20,20,20,255"/><Option name="name" value="star"/><Option name="size" value="7.5"/></Option></layer></symbol>
        </symbols>
      </renderer-v2>"""


def _qgis_project_xml(title: str, specs: list[QGISLayerSpec], fields: list[str], idx: int, extent: tuple[float, float, float, float]) -> str:
    layer_blocks = []
    layer_tree = []
    for layer_idx, spec in enumerate(specs, start=1):
        layer_id = f"{spec.name}_{idx}_{layer_idx}"
        layer_tree.append(f'    <layer-tree-layer checked="Qt::Checked" id="{escape(layer_id)}" name="{escape(spec.name)}" source="./data/{escape(spec.name)}.geojson" providerKey="ogr"/>')
        layer_blocks.append(
            f"""
    <maplayer type="vector" geometry="{_geometry_qgis_type(spec.geometry)}" hasScaleBasedVisibilityFlag="0" labelsEnabled="1">
      <id>{escape(layer_id)}</id>
      <datasource>./data/{escape(spec.name)}.geojson</datasource>
      <layername>{escape(spec.name)}</layername>
      <provider encoding="UTF-8">ogr</provider>
      <srs><spatialrefsys><authid>EPSG:4326</authid></spatialrefsys></srs>
      {_qgis_renderer_xml(spec, fields[1])}
      <labeling type="simple"><settings><text-style fieldName="{escape(fields[0])}" isExpression="0" fontSize="9" fontWeight="50"/><text-buffer bufferDraw="1" bufferSize="1" bufferColor="255,255,255,210"/></settings></labeling>
    </maplayer>"""
        )
    xmin, ymin, xmax, ymax = extent
    return f"""<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="3.22.4-Bialowieza" projectname="{escape(title)}">
  <title>{escape(title)}</title>
  <projectCrs><spatialrefsys><authid>EPSG:4326</authid></spatialrefsys></projectCrs>
  <layer-tree-group checked="Qt::Checked" name="" expanded="1">
{chr(10).join(layer_tree)}
  </layer-tree-group>
  <mapcanvas name="theMapCanvas" annotationsVisible="1">
    <extent><xmin>{xmin:.6f}</xmin><ymin>{ymin:.6f}</ymin><xmax>{xmax:.6f}</xmax><ymax>{ymax:.6f}</ymax></extent>
    <rotation>0</rotation>
    <destinationsrs><spatialrefsys><authid>EPSG:4326</authid></spatialrefsys></destinationsrs>
  </mapcanvas>
  <projectlayers>{''.join(layer_blocks)}
  </projectlayers>
  <Layouts>
    <Layout name="Main Map" printResolution="300">
      <pageCollection><symbol type="fill" name=""></symbol></pageCollection>
      <LayoutItem type="map" id="seed-overview-map" x="12" y="22" width="255" height="158" extent="{_extent_text(extent)}"/>
      <LayoutItem type="label" id="seed-title" text="{escape(title)}" x="12" y="8" width="190" height="10" fontSize="18"/>
      <LayoutItem type="legend" id="seed-layer-legend" x="272" y="24" width="55" height="82"/>
    </Layout>
  </Layouts>
  <properties>
    <entry key="Paths/Absolute" value="false"/>
    <entry key="Gui/LayoutSeedQuality" value="nonblank-main-map-with-layer-metadata"/>
  </properties>
</qgis>
"""


def generate_qgis_seeds() -> list[dict]:
    out_dir = CACHE / "qgis_seeds"
    resources = out_dir / "resources"
    resources.mkdir(parents=True, exist_ok=True)
    manifest: list[dict] = []
    for idx, (slug, title, geometry, layers, fields) in enumerate(QGIS_TOPICS, start=1):
        seed_id = f"qgis_{slug.replace('-', '_')}_{idx:02d}"
        specs = [
            QGISLayerSpec(
                name=layers[0],
                geometry=geometry,
                fields=fields,
                color=QGIS_COLORS[idx % len(QGIS_COLORS)],
                symbol=QGIS_POINT_SYMBOLS[idx % len(QGIS_POINT_SYMBOLS)],
            ),
            QGISLayerSpec(
                name=layers[1],
                geometry=_secondary_geometry(geometry),
                fields=fields,
                color=QGIS_COLORS[(idx + 3) % len(QGIS_COLORS)],
                symbol=QGIS_POINT_SYMBOLS[(idx + 2) % len(QGIS_POINT_SYMBOLS)],
            ),
        ]
        collections: list[dict] = []
        with tempfile.TemporaryDirectory() as td:
            project_dir = Path(td) / seed_id
            data_dir = project_dir / "data"
            for layer_idx, spec in enumerate(specs):
                collection = _geojson_feature_collection(spec.name, spec.geometry, fields, idx, layer_idx)
                collections.append(collection)
                _write(data_dir / f"{spec.name}.geojson", json.dumps(collection, ensure_ascii=False, indent=2))
            extent = _collect_extent(collections)
            _write(project_dir / f"{seed_id}.qgs", _qgis_project_xml(title, specs, fields, idx, extent))
            _write(
                project_dir / "README_seed.md",
                (
                    f"# {title}\n\n"
                    f"Layers: {', '.join(layers)}. Fields: {', '.join(fields + ['status'])}. "
                    f"Geometry focus: {geometry}. Main Map includes a map item over extent {_extent_text(extent)}.\n"
                ),
            )
            archive = resources / f"{seed_id}.tgz"
            _tar_dir(project_dir, archive)
        layer_details = [
            {
                "name": spec.name,
                "geometry": spec.geometry,
                "feature_count": len(collections[layer_idx]["features"]),
                "fields": fields + ["status"],
                "style": {
                    "color_rgba": spec.color,
                    "renderer": "categorized by status" if spec.geometry == "point" else "single symbol",
                    "label_field": fields[0],
                },
            }
            for layer_idx, spec in enumerate(specs)
        ]
        task_affordances = [
            f"Use the non-empty Main Map layout with map extent {_extent_text(extent)}.",
            f"Compare and restyle the {specs[0].geometry} layer {specs[0].name} against the {specs[1].geometry} layer {specs[1].name}.",
            f"Inspect attributes {fields[0]}, {fields[1]}, and status for feature-specific tasks.",
            "Export the Main Map after adding or verifying visible map, label, or style changes.",
        ]
        manifest.append(
            {
                "seed_id": seed_id,
                "local_path": str(archive),
                "format": "tgz",
                "file_size": archive.stat().st_size,
                "downloaded": True,
                "tags": ["qgis", "overlay", "gis-project", geometry, slug],
                "metadata": {
                    "project_name": title,
                    "seed_summary": (
                        f"QGIS 3 project for {title} with {len(layers)} styled vector layers, "
                        "visible map canvas extent, labels, and a non-empty Main Map layout."
                    ),
                    "project_file": f"{seed_id}.qgs",
                    "layer_names": layers,
                    "layer_details": layer_details,
                    "feature_counts": {detail["name"]: detail["feature_count"] for detail in layer_details},
                    "layout_names": ["Main Map"],
                    "layout_items": [
                        {
                            "layout": "Main Map",
                            "type": "map",
                            "x": 12,
                            "y": 22,
                            "width": 255,
                            "height": 158,
                            "extent": _extent_text(extent),
                        },
                        {
                            "layout": "Main Map",
                            "type": "label",
                            "text": title,
                            "x": 12,
                            "y": 8,
                            "width": 190,
                            "height": 10,
                        },
                    ],
                    "layout_item_count": 3,
                    "map_extent": _extent_text(extent),
                    "visual_description": (
                        f"{title} map with {layers[0]} and {layers[1]} layers already visible, "
                        "colored symbology, labels, and an exportable Main Map layout."
                    ),
                    "geometry_focus": geometry,
                    "attribute_fields": fields + ["status"],
                    "task_affordances": task_affordances,
                    "likely_task_focus": [
                        "layer styling",
                        "labels",
                        "feature inspection",
                        "layout edits",
                        "processing/export",
                    ],
                    "avoid_task_patterns": [
                        "do not ask for exporting a blank or newly created empty layout",
                        "do not ignore the existing map extent and layer names",
                    ],
                },
            }
        )
    _write(out_dir / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def _rewrite_manifest_paths(app: str, remote_root: str) -> None:
    manifest_path = CACHE / f"{app}_seeds" / "manifest.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    for item in data:
        item["local_path"] = str(Path(remote_root) / "cache" / f"{app}_seeds" / "resources" / Path(item["local_path"]).name)
    manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--remote-root", default="", help="Rewrite manifest local_path values for a remote repo root.")
    args = parser.parse_args()
    godot = generate_godot_seeds()
    qgis = generate_qgis_seeds()
    if args.remote_root:
        _rewrite_manifest_paths("godot", args.remote_root)
        _rewrite_manifest_paths("qgis", args.remote_root)
    print(f"generated godot={len(godot)} qgis={len(qgis)}")


if __name__ == "__main__":
    main()
