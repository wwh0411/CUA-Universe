"""QGIS application adapter for file-based synthesis on the GMQ overlay."""

from __future__ import annotations

import json
import re
import shlex
import tarfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.seed_manifest import SeedRecord


QGIS_SYNTHESIS_PROMPT = """\
You are designing a file-based desktop GUI benchmark task for QGIS 3.

You are given a specific QGIS project seed, screenshots from exploring it in
QGIS Desktop, and a tool chain that the task should naturally require. Generate
ONE complete task package as JSON.

Requirements:
1. Ground the task in the exact opened map project, layers, layouts, and visible data.
2. The instruction must describe the final map/project outcome, not click-by-click steps.
3. Prefer persistent edits to the `.qgs`/`.qgz` project, layer styling, labels,
   layouts, saved layer files, or exported map artifacts.
4. Use only layer names, layout names, field names, data files, CRS values, and
   output paths that are present in the current seed metadata or exact current
   tool chain. Do not invent generic GIS examples such as districts,
   population density, San Francisco coordinates, parcels, roads, or zones
   unless those names are explicitly present in this seed.
5. Do not create a new layer or add new features unless the required tool chain
   explicitly includes `qgis_layer_create_vector` or `qgis_feature_add`. When
   creating features is required, the new layer name, fields, attributes, and
   coordinates must still match the current seed's domain and extent.
6. Keep task complexity close to the required tool chain. For a style-plus-export
   task, generate only the style/edit command(s), the export/save command, and
   termination guidance; do not add unrelated processing, diagnostics, or
   companion deliverables.
7. If CLI tools or scripts modify the project/layers on disk, task_guidance must
   tell the agent to reload/reopen the project in QGIS before visual verification.
8. The verifier must inspect persistent files such as the project XML, output
   layer, or exported artifact. The unchanged seed should score 0.0 or near 0.0.
   Prefer an entrypoint `verify(result, expected, **kwargs)`; if using a helper
   such as `verify_map(result_vm_path)`, make sure the rollout wrapper can call
   it by parameter name.
9. `result_vm_path` should point to the project file for project edits, or to the
   requested export/output file for pure export tasks.
10. QGIS tasks must never request Blender/3D export formats such as `.glb`,
   `.gltf`, `.blend`, or `.obj`. Use QGIS-native outputs such as `.qgs`, `.qgz`,
   `.geojson`, `.gpkg`, `.pdf`, `.png`, `.svg`, `.tif`, or `.csv`.

Return ONLY one JSON block with the usual file_based_synthesis task fields.
"""


QGIS_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "qgis_app_open": ("open", "project", "gui"),
    "qgis_project_new": ("project", "new", "create"),
    "qgis_project_open": ("project", "open"),
    "qgis_project_save": ("project", "save"),
    "qgis_project_info": ("project", "info", "inspect"),
    "qgis_project_set_crs": ("crs", "coordinate", "set"),
    "qgis_layer_create_vector": ("layer", "create", "vector"),
    "qgis_layer_list": ("layer", "list"),
    "qgis_layer_info": ("layer", "info", "inspect"),
    "qgis_layer_remove": ("layer", "remove"),
    "qgis_feature_add": ("feature", "add"),
    "qgis_feature_list": ("feature", "list"),
    "qgis_layout_create": ("layout", "create"),
    "qgis_layout_list": ("layout", "list"),
    "qgis_layout_info": ("layout", "info", "inspect"),
    "qgis_layout_remove": ("layout", "remove"),
    "qgis_layout_add_map": ("layout", "map", "add"),
    "qgis_layout_add_label": ("layout", "label", "add"),
    "qgis_export_presets": ("export", "presets"),
    "qgis_export_pdf": ("export", "pdf"),
    "qgis_export_image": ("export", "image"),
    "qgis_process_list": ("list", "processing", "algorithms"),
    "qgis_process_help": ("help", "parameters", "algorithm"),
    "qgis_process_run": ("run", "processing", "algorithm"),
    "qgis_session_status": ("session", "status", "window"),
    "qgis_session_history": ("session", "history"),
    "qgis_repl": ("repl", "session", "interactive"),
}


def _read_qgis_project_xml(path: Path) -> str:
    if path.suffix.lower() == ".qgz":
        with zipfile.ZipFile(path) as zf:
            qgs_names = [name for name in zf.namelist() if name.endswith(".qgs")]
            if not qgs_names:
                return ""
            return zf.read(qgs_names[0]).decode("utf-8", errors="ignore")
    return path.read_text(encoding="utf-8", errors="ignore")


@register_adapter
class QGISAdapter(AppAdapter):
    """Adapter for QGIS project seeds packaged as `.qgs`, `.qgz`, or tarballs."""

    name = "qgis"
    supported_formats = ["qgs", "qgz", "tgz", "tar.gz"]

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        path = Path(seed.local_path)
        meta: dict[str, Any] = {
            "introspection_source": "qgis_project_xml",
            "project_name": path.stem,
        }
        try:
            xml_text = ""
            project_member = ""
            member_names: list[str] = []
            if seed.format in {"tgz", "tar.gz"}:
                with tarfile.open(path, "r:gz") as tar:
                    member_names = [m.name for m in tar.getmembers() if m.isfile()]
                    qgs_members = [name for name in member_names if name.endswith((".qgs", ".qgz"))]
                    if qgs_members:
                        project_member = qgs_members[0]
                        extracted = tar.extractfile(project_member)
                        if extracted is not None:
                            if project_member.endswith(".qgz"):
                                with zipfile.ZipFile(extracted) as zf:
                                    qgs_names = [name for name in zf.namelist() if name.endswith(".qgs")]
                                    if qgs_names:
                                        xml_text = zf.read(qgs_names[0]).decode("utf-8", errors="ignore")
                            else:
                                xml_text = extracted.read().decode("utf-8", errors="ignore")
            else:
                xml_text = _read_qgis_project_xml(path)
                project_member = path.name
            root = ET.fromstring(xml_text)
            project_title = root.get("projectname") or root.findtext("title") or path.stem
            layer_names = [
                (node.text or "").strip()
                for node in root.findall(".//maplayer/layername")
                if (node.text or "").strip()
            ]
            layout_names = re.findall(r'<Layout[^>]+name="([^"]+)"', xml_text)
            meta.update(
                {
                    "project_name": project_title,
                    "layer_count": len(layer_names),
                    "layer_names": layer_names[:80],
                    "layout_count": len(layout_names),
                    "layout_names": layout_names[:40],
                    "project_file": project_member,
                    "project_files": member_names[:100],
                    "has_labeling": "<labeling" in xml_text or "labeling" in xml_text,
                    "project_xml_preview": xml_text[:5000],
                }
            )
        except Exception as exc:
            meta["error"] = str(exc)
        (output_dir / f"{seed.seed_id}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return meta

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        filename = Path(seed.local_path).name
        if seed.format in {"tgz", "tar.gz"}:
            project_dir = f"/home/user/Desktop/{seed.seed_id}"
            project_file = str(seed.metadata.get("project_file") or f"{seed.seed_id}.qgs")
            return {
                "source_vm_path": f"/home/user/Documents/{filename}",
                "launch_vm_path": f"{project_dir}/{project_file}",
                "project_vm_path": f"{project_dir}/{project_file}",
                "project_dir_vm_path": project_dir,
            }
        project_path = f"/home/user/Documents/{filename}"
        return {
            "source_vm_path": project_path,
            "launch_vm_path": project_path,
            "project_vm_path": project_path,
        }

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        ok = vm.upload_file(seed.local_path, paths["source_vm_path"])
        if not ok:
            raise RuntimeError(f"Failed to upload QGIS seed: {seed.local_path}")
        if seed.format in {"tgz", "tar.gz"}:
            cmd = (
                f"rm -rf {shlex.quote(paths['project_dir_vm_path'])} && "
                f"mkdir -p {shlex.quote(paths['project_dir_vm_path'])} && "
                f"tar xzf {shlex.quote(paths['source_vm_path'])} "
                f"-C {shlex.quote(paths['project_dir_vm_path'])} && "
                "python3 - <<'PYQGISEED'\n"
                "from pathlib import Path\n"
                "import xml.etree.ElementTree as ET\n"
                f"project_dir = Path({paths['project_dir_vm_path']!r})\n"
                f"project_file = project_dir / {Path(paths['launch_vm_path']).name!r}\n"
                "if project_file.exists():\n"
                "    text = project_file.read_text(encoding='utf-8', errors='ignore')\n"
                "    text = text.replace('<datasource>./data/', f'<datasource>{project_dir}/data/')\n"
                "    text = text.replace('<datasource>data/', f'<datasource>{project_dir}/data/')\n"
                "    try:\n"
                "        root = ET.fromstring(text)\n"
                "        if root.find('layer-tree-group') is None:\n"
                "            group = ET.Element('layer-tree-group', {'expanded': '1', 'checked': 'Qt::Checked', 'name': ''})\n"
                "            projectlayers = root.find('projectlayers')\n"
                "            if projectlayers is not None:\n"
                "                for layer in projectlayers.findall('maplayer'):\n"
                "                    layer_id = (layer.findtext('id') or '').strip()\n"
                "                    layer_name = (layer.findtext('layername') or layer_id).strip()\n"
                "                    if layer_id:\n"
                "                        ET.SubElement(group, 'layer-tree-layer', {\n"
                "                            'expanded': '1',\n"
                "                            'checked': 'Qt::Checked',\n"
                "                            'id': layer_id,\n"
                "                            'name': layer_name,\n"
                "                            'providerKey': (layer.findtext('provider') or 'ogr').strip(),\n"
                "                            'source': (layer.findtext('datasource') or '').strip(),\n"
                "                        })\n"
                "            insert_at = list(root).index(projectlayers) + 1 if projectlayers is not None else 0\n"
                "            root.insert(insert_at, group)\n"
                "            text = ET.tostring(root, encoding='unicode')\n"
                "    except Exception as exc:\n"
                "        print(f'qgis seed normalization warning: {exc}')\n"
                "    project_file.write_text(text, encoding='utf-8')\n"
                "PYQGISEED"
            )
            out = vm.shell(cmd, wait=1.0)
            if not out.get("ok"):
                raise RuntimeError(f"Failed to extract QGIS seed: {out.get('stderr', '')}")
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        project_path = vm_paths["launch_vm_path"]
        profile_dir = f"/tmp/osworld-qgis-profile-{re.sub(r'[^A-Za-z0-9_.-]+', '_', seed.seed_id)}"
        quoted_project = shlex.quote(project_path)
        quoted_profile_dir = shlex.quote(profile_dir)
        return (
            f"test -f {quoted_project} && "
            f"rm -rf {quoted_profile_dir} && mkdir -p {quoted_profile_dir} && "
            "DISPLAY=:0 qgis --noversioncheck --nologo "
            f"--profiles-path {quoted_profile_dir} --profile rollout "
            f"{quoted_project} >/tmp/qgis.log 2>&1 &"
        )

    def build_kill_cmd(self) -> str:
        return "pkill -9 -x qgis.bin 2>/dev/null; pkill -9 -x qgis 2>/dev/null; true"

    def get_post_launch_commands(self, seed: SeedRecord, vm_paths: dict[str, str]) -> list[str]:
        return [
            (
                "DISPLAY=:0 wmctrl -a QGIS >/dev/null 2>&1 || "
                "DISPLAY=:0 xdotool search --onlyvisible --class qgis windowactivate %@ >/dev/null 2>&1 || true; "
                "python3 - <<'PYQGISPOST' >/tmp/qgis_post_launch.log 2>&1\n"
                "import os, time\n"
                "os.environ.setdefault('DISPLAY', ':0')\n"
                "try:\n"
                "    import pyautogui\n"
                "    pyautogui.hotkey('alt', 'space')\n"
                "    pyautogui.press('escape')\n"
                "    time.sleep(0.5)\n"
                "    for _ in range(3):\n"
                "        pyautogui.doubleClick(590, 310, interval=0.15)\n"
                "        time.sleep(3)\n"
                "    print('post-launch-clicks-ok')\n"
                "except Exception as exc:\n"
                "    print(f'post-launch-clicks-error: {exc}')\n"
                "PYQGISPOST"
            ),
        ]

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        return (
            f"Explore the QGIS project at {vm_paths['launch_vm_path']}. Focus on the Layers panel, "
            "map canvas, attribute tables, layer styling/labels, processing toolbox, print layouts, "
            "and export workflows. If a CLI command changes the project or layer data on disk, reopen "
            "or reload the project/layer in QGIS and visually confirm the map canvas reflects it."
        )

    def get_app_description(self) -> str:
        return (
            "QGIS Desktop is a GIS application for map projects, vector/raster layers, symbology, "
            "labels, spatial processing, layouts, and map exports. The overlay provides QGIS 3.22 "
            "as `qgis` and processing access through `qgis_process`. CLI processing can create or "
            "modify files, but QGIS Desktop may keep the old project/layer state visible until the "
            "project or layer is reloaded."
        )

    def get_app_launch_wait(self) -> float:
        return 18.0

    def get_readiness_command(self) -> str | None:
        return "pgrep -a 'qgis|qgis.bin' >/dev/null && echo available"

    def get_default_export_extension(self, tool_chain: list[dict[str, Any]] | None = None) -> str:
        names = {
            str(item.get("name", "") or "").lower()
            for item in (tool_chain or [])
            if isinstance(item, dict)
        }
        if any("pdf" in name for name in names):
            return ".pdf"
        if any("image" in name or "png" in name for name in names):
            return ".png"
        if any("geojson" in name or "feature" in name or "layer" in name for name in names):
            return ".geojson"
        return ".qgs"

    def get_allowed_export_suffixes(self) -> tuple[str, ...] | None:
        return (
            ".qgs",
            ".qgz",
            ".geojson",
            ".gpkg",
            ".pdf",
            ".png",
            ".svg",
            ".jpg",
            ".jpeg",
            ".tif",
            ".tiff",
            ".csv",
            ".json",
        )

    def validate_export_task(self, pkg: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        result_vm_path = str(pkg.get("result_vm_path") or "")
        expected = pkg.get("expected") if isinstance(pkg.get("expected"), dict) else {}
        paths = [result_vm_path]
        if isinstance(expected, dict):
            export_path = expected.get("export_vm_path")
            if isinstance(export_path, str):
                paths.append(export_path)
        invalid_suffixes = (".glb", ".gltf", ".blend", ".obj", ".fbx", ".stl")
        for path in paths:
            lowered = path.lower()
            if lowered.endswith(invalid_suffixes):
                errors.append(
                    f"qgis tasks must not use Blender/3D export path {path!r}; "
                    "use a QGIS-native artifact such as .qgs, .geojson, .pdf, .png, or .gpkg"
                )
        return errors

    def get_exploration_goals(self):
        return [
            "gui_menus",
            {
                "name": "qgis_layers_canvas_and_attributes",
                "prompt": (
                    "Explore the QGIS Layers panel, map canvas, layer context menus, and attribute "
                    "tables. Identify reliable paths for toggling layers, inspecting features, "
                    "styling symbols, and enabling labels."
                ),
            },
            {
                "name": "qgis_layouts_and_exports",
                "prompt": (
                    "Explore print layouts, layout item editing, titles/labels, map items, and "
                    "PDF/image export dialogs for the opened seed project."
                ),
            },
            {
                "name": "qgis_processing_and_reload",
                "prompt": (
                    "Explore the Processing toolbox and project/layer reload behavior after files "
                    "change on disk. Look for prompts, refresh actions, and close/reopen workflows."
                ),
            },
        ]

    def get_cli_registry(self) -> list[dict[str, Any]]:
        cli_path = Path(__file__).resolve().parent.parent.parent / "tool_definitions" / "qgis-cli.json"
        if not cli_path.exists():
            return []
        return json.loads(cli_path.read_text(encoding="utf-8"))

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **CRITICAL - QGIS CLI/GUI sync:**\n"
            "  `qgis_process` and shell/Python CLI commands operate on disk files or separate QGIS "
            "runtime state. The open QGIS Desktop window may still show the old map, old layer data, "
            "or old layout. After any CLI edit to a `.qgs`/`.qgz`, GeoPackage, shapefile, raster, or "
            "export target, go back to the GUI and reload/reopen the project or affected layer. If QGIS "
            "asks about unsaved changes, save or discard deliberately, then visually confirm the Layers "
            "panel/map canvas/layout shows the new state before finishing."
        )

    def get_synthesis_prompt(self) -> str:
        return QGIS_SYNTHESIS_PROMPT

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return QGIS_TOOL_SEMANTIC_TOKENS

    def postprocess_task_package(
        self,
        pkg: dict[str, Any],
        seed: SeedRecord,
        tool_chain: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Add QGIS CLI-Anything commands without erasing selected GUI steps."""
        pkg = dict(pkg)
        instruction = str(pkg.get("instruction") or "")
        guidance = str(pkg.get("task_guidance") or "")
        text = f"{instruction}\n{guidance}".lower()
        vm_paths = self.get_vm_paths(seed)
        project_path = vm_paths.get("launch_vm_path") or vm_paths.get("project_vm_path") or "{project_path}"
        layer = self._guess_layer_name(text, seed)
        field = self._guess_field_name(text, seed)
        numeric_field = self._guess_numeric_field_name(text, seed)
        label_field = self._guess_label_field_name(text, seed)
        layout = self._guess_layout_name(text, seed)

        has_gui_chain = any(
            isinstance(tool, dict) and str(tool.get("mode", "") or "").lower() == "gui"
            for tool in (tool_chain or [])
        )
        gui_steps: list[str] = []
        cli_steps: list[str] = []
        if has_gui_chain:
            for tool in tool_chain or []:
                if not isinstance(tool, dict):
                    continue
                if str(tool.get("mode", "") or "").lower() != "gui":
                    continue
                name = str(tool.get("name") or "qgis_gui_step")
                desc = str(tool.get("description") or "").strip()
                usage = str(tool.get("usage") or "").strip()
                detail = desc or usage
                if detail:
                    gui_steps.append(f"- `{name}`: {detail}")
                else:
                    gui_steps.append(f"- `{name}`")

        steps: list[str] = []
        style_layer = layer
        if "native:joinattributesbylocation" in text or "joinattributesbylocation" in text or "spatial join" in text:
            join_layer = self._guess_join_layer_name(text, seed, layer)
            output_path = self._guess_vector_export_path(text, pkg, seed, default_name=f"{layer}_joined.gpkg")
            style_layer = Path(output_path).stem
            steps.append(
                "1. Run the spatial join through CLI-Anything and sync the GUI: "
                f"`cli-anything-qgis --sync-gui --json --project {project_path} process run "
                f"native:joinattributesbylocation --param INPUT={layer} --param JOIN={join_layer} "
                f"--param PREDICATE=intersects --param OUTPUT={output_path}`. "
                "For `native:joinattributesbylocation`, this wrapper writes the output layer, adds it to "
                "the project, and saves the project."
            )
        if "native:buffer" in text or "buffer" in text:
            buffer_layer = self._guess_buffer_layer_name(text, seed, layer)
            distance = self._guess_distance_meters(text)
            output_path = self._guess_geojson_export_path(text, pkg, seed, buffer_layer, suffix="buffer_500m")
            steps.append(
                "1. Create the buffer through CLI-Anything and sync the GUI: "
                f"`cli-anything-qgis --sync-gui --json --project {project_path} process run "
                f"native:buffer --param INPUT={buffer_layer} --param DISTANCE={distance} "
                f"--param SEGMENTS=8 --param OUTPUT={output_path}`. "
                "For `native:buffer`, this wrapper writes the GeoJSON, adds the output layer to the "
                "project, saves the project, and reopens/focuses QGIS when `--sync-gui` is present."
            )
        if "basicstatisticsforfields" in text or ("statistics" in text and field):
            steps.append(
                "1. Calculate field statistics through CLI-Anything: "
                f"`cli-anything-qgis --json --project {project_path} process run "
                f"native:basicstatisticsforfields --param INPUT=./data/{layer}.geojson "
                f"--param FIELD_NAME={numeric_field} --param OUTPUT=/home/user/Desktop/{seed.seed_id}/{numeric_field}_stats.json`."
            )
        if "categorized" in text or "categorised" in text:
            ramp = "red-yellow-green" if ("red" in text and "green" in text) else "red-yellow-green"
            steps.append(
                "2. Apply categorized symbology through CLI-Anything and sync the GUI: "
                f"`cli-anything-qgis --sync-gui --json --project {project_path} layer "
                f"style-categorized --layer \"{style_layer}\" --field \"{field}\" --ramp \"{ramp}\"`."
            )
        elif "graduated" in text:
            ramp = "light-yellow-dark-red" if ("yellow" in text and "red" in text) else "red"
            classes_match = re.search(r"(\d+)\s+classes", text)
            classes = classes_match.group(1) if classes_match else "5"
            steps.append(
                "2. Apply graduated symbology through CLI-Anything and sync the GUI: "
                f"`cli-anything-qgis --sync-gui --json --project {project_path} layer "
                f"style-graduated --layer \"{style_layer}\" --field \"{numeric_field}\" --classes {classes} --ramp \"{ramp}\"`."
            )
        elif any(token in text for token in ("red circle", "red circles", "marker", "markers", "simple marker")):
            color = "red" if "red" in text else "#ff0000"
            size_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:mm|millimeter|diameter)", text)
            size = size_match.group(1) if size_match else "8"
            steps.append(
                "2. Apply simple marker styling through CLI-Anything and sync the GUI: "
                f"`cli-anything-qgis --sync-gui --json --project {project_path} layer "
                f"style-simple --layer \"{layer}\" --color \"{color}\" --size {size} --shape circle`."
            )
        if "label" in text and field:
            font_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:pt|point|font)", text)
            font_size = font_match.group(1) if font_match else "14"
            bold_arg = " --bold" if "bold" in text else ""
            steps.append(
                "3. Configure labels through CLI-Anything and sync the GUI: "
                f"`cli-anything-qgis --sync-gui --json --project {project_path} layer "
                f"label-simple --layer \"{style_layer}\" --field \"{label_field}\" --font-size {font_size}{bold_arg}`."
            )
        project_save_path = self._project_save_result_path(pkg)
        if project_save_path:
            steps.append(
                "4. Save the edited project to the verifier result path through CLI-Anything and sync the GUI: "
                f"`cli-anything-qgis --sync-gui --json --project {project_path} project save {project_save_path}`."
            )
        if "export" in text and "pdf" in text:
            export_path = self._guess_pdf_export_path(text, pkg, seed)
            steps.append(
                "4. Export the layout through CLI-Anything: "
                f"`cli-anything-qgis --json --project {project_path} export pdf {export_path} "
                f"--layout \"{layout}\" --dpi 300 --overwrite`."
            )
        elif "export" in text and any(ext in text for ext in ("png", "image", ".jpg", ".jpeg", ".tif", ".tiff")):
            export_path = self._guess_image_export_path(text, pkg, seed)
            steps.append(
                "4. Export the layout image through CLI-Anything: "
                f"`cli-anything-qgis --json --project {project_path} export image {export_path} "
                f"--layout \"{layout}\" --dpi 300 --overwrite`."
            )
        if steps:
            cli_steps = [
                {"index": idx + 1, "code": re.search(r"`([^`]+)`", step).group(1)}
                for idx, step in enumerate(steps)
                if "`" in step and re.search(r"`([^`]+)`", step)
            ]
            if has_gui_chain:
                final_idx = len(steps) + 1
                steps.append(
                    f"{final_idx}. After each CLI edit with `--sync-gui`, inspect the QGIS window and continue "
                    "with the selected GUI operations. Finish only after the visible project or exported artifact "
                    "matches the task."
                )
                guidance_parts = [
                    guidance.strip() or instruction.strip(),
                    "Use CLI-Anything for the CLI-backed edits below, then use the QGIS GUI for the selected GUI steps. Do not treat the CLI commands as a complete replacement for the GUI part of this task.",
                    "CLI-Anything steps:\n" + "\n\n".join(steps),
                ]
                if gui_steps:
                    guidance_parts.append("Selected GUI steps to execute in QGIS:\n" + "\n".join(gui_steps))
                pkg["task_guidance"] = "\n\n".join(part for part in guidance_parts if part)
            else:
                steps.append(
                    f"{len(steps) + 1}. After the required CLI-Anything commands return rc=0 and expected files "
                    "are written, inspect the output once and terminate with success."
                )
                pkg["task_guidance"] = (
                    "Prefer CLI-Anything wrapper commands for persistent QGIS edits in this CLI-backed task.\n\n"
                    + "\n\n".join(steps)
                )
            pkg["cli_steps"] = cli_steps
        return pkg

    def _guess_layer_name(self, text: str, seed: SeedRecord) -> str:
        layer_names = list(seed.metadata.get("layer_names") or [])
        for name in layer_names:
            lowered = str(name).lower()
            singular = lowered[:-1] if lowered.endswith("s") else lowered
            if lowered in text or singular in text:
                return str(name)
        return str(layer_names[0]) if layer_names else "stations"

    def _guess_join_layer_name(self, text: str, seed: SeedRecord, input_layer: str) -> str:
        layer_names = [str(name) for name in (seed.metadata.get("layer_names") or [])]
        for name in layer_names:
            lowered = name.lower()
            singular = lowered[:-1] if lowered.endswith("s") else lowered
            if name != input_layer and (lowered in text or singular in text):
                return name
        for name in layer_names:
            if name != input_layer:
                return name
        return "gauges"

    def _guess_buffer_layer_name(self, text: str, seed: SeedRecord, default_layer: str) -> str:
        layer_names = [str(name) for name in (seed.metadata.get("layer_names") or [])]
        buffer_hints = ("campus", "station", "asset", "basin", "risk_zone", "lookout", "gauge")
        for hint in buffer_hints:
            if hint in text:
                for name in layer_names:
                    lowered = name.lower()
                    singular = lowered[:-1] if lowered.endswith("s") else lowered
                    if hint in {lowered, singular} or hint in lowered:
                        return name
        return default_layer

    def _guess_distance_meters(self, text: str) -> str:
        km_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:-| )?(?:km|kilometer|kilometre)", text)
        if km_match:
            return str(float(km_match.group(1)) * 1000).rstrip("0").rstrip(".")
        meter_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:-| )?(?:m|meter|metre)", text)
        return meter_match.group(1) if meter_match else "500"

    def _guess_field_name(self, text: str, seed: SeedRecord) -> str:
        fields = list(seed.metadata.get("attribute_fields") or [])
        for preferred in ("ridership", "population", "value", "count", "name"):
            if preferred in text and preferred in {str(f).lower() for f in fields}:
                return preferred
        for field in fields:
            if str(field).lower() in text:
                return str(field)
        return str(fields[0]) if fields else "ridership"

    def _guess_numeric_field_name(self, text: str, seed: SeedRecord) -> str:
        fields = [str(field) for field in (seed.metadata.get("attribute_fields") or [])]
        lowered = {field.lower(): field for field in fields}
        numeric_hints = (
            "ridership",
            "students",
            "risk",
            "severity",
            "condition",
            "priority_level",
            "population",
            "value",
            "count",
            "score",
        )
        for hint in numeric_hints:
            if hint in text and hint in lowered:
                return lowered[hint]
        for hint in numeric_hints:
            if hint in lowered:
                return lowered[hint]
        return self._guess_field_name(text, seed)

    def _guess_label_field_name(self, text: str, seed: SeedRecord) -> str:
        fields = [str(field) for field in (seed.metadata.get("attribute_fields") or [])]
        lowered = {field.lower(): field for field in fields}
        for field in fields:
            if field.lower() in text and field.lower() not in {"ridership", "students", "risk", "severity"}:
                return field
        for hint in ("name", "station_name", "district", "basin_name", "zone", "asset", "condition"):
            if hint in lowered:
                return lowered[hint]
        return self._guess_field_name(text, seed)

    def _guess_layout_name(self, text: str, seed: SeedRecord) -> str:
        layout_names = list(seed.metadata.get("layout_names") or [])
        for name in layout_names:
            if str(name).lower() in text:
                return str(name)
        return str(layout_names[0]) if layout_names else "Main Map"

    def _guess_pdf_export_path(self, text: str, pkg: dict[str, Any], seed: SeedRecord) -> str:
        expected = pkg.get("expected") if isinstance(pkg.get("expected"), dict) else {}
        if isinstance(expected, dict) and isinstance(expected.get("export_vm_path"), str):
            return expected["export_vm_path"]
        result_path = pkg.get("result_vm_path")
        if isinstance(result_path, str) and result_path.lower().endswith(".pdf"):
            return result_path
        quoted = re.search(r"['\"]([^'\"]+\.pdf)['\"]", text)
        filename = quoted.group(1) if quoted else f"{seed.seed_id}_map.pdf"
        if filename.startswith("/"):
            return filename
        return f"/home/user/Desktop/{seed.seed_id}/{filename}"

    def _guess_image_export_path(self, text: str, pkg: dict[str, Any], seed: SeedRecord) -> str:
        expected = pkg.get("expected") if isinstance(pkg.get("expected"), dict) else {}
        if isinstance(expected, dict):
            for key in ("export_vm_path", "output_vm_path", "image_vm_path"):
                value = expected.get(key)
                if isinstance(value, str) and value.lower().endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff")):
                    return value
        result_path = pkg.get("result_vm_path")
        if isinstance(result_path, str) and result_path.lower().endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff")):
            return result_path
        quoted = re.search(r"['\"]([^'\"]+\.(?:png|jpg|jpeg|tif|tiff))['\"]", text)
        filename = quoted.group(1) if quoted else f"{seed.seed_id}_map.png"
        if filename.startswith("/"):
            return filename
        return f"/home/user/Desktop/{filename}"

    def _project_save_result_path(self, pkg: dict[str, Any]) -> str:
        result_path = pkg.get("result_vm_path")
        if isinstance(result_path, str) and result_path.lower().endswith((".qgs", ".qgz")):
            return result_path
        expected = pkg.get("expected") if isinstance(pkg.get("expected"), dict) else {}
        if isinstance(expected, dict):
            for key in ("output_vm_path", "project_result_vm_path"):
                value = expected.get(key)
                if isinstance(value, str) and value.lower().endswith((".qgs", ".qgz")):
                    return value
            file_exists = expected.get("file_exists")
            if isinstance(file_exists, list):
                for value in file_exists:
                    if isinstance(value, str) and value.lower().endswith((".qgs", ".qgz")):
                        return value
        return ""

    def _guess_geojson_export_path(
        self,
        text: str,
        pkg: dict[str, Any],
        seed: SeedRecord,
        layer: str,
        *,
        suffix: str,
    ) -> str:
        expected = pkg.get("expected") if isinstance(pkg.get("expected"), dict) else {}
        if isinstance(expected, dict):
            file_exists = expected.get("file_exists")
            if isinstance(file_exists, list):
                for value in file_exists:
                    if isinstance(value, str) and value.lower().endswith(".geojson"):
                        return value
        for key in ("export_vm_path", "output_vm_path", "result_vm_path"):
            if isinstance(expected, dict) and isinstance(expected.get(key), str):
                value = expected[key]
                if value.lower().endswith(".geojson"):
                    return value
        result_path = pkg.get("result_vm_path")
        if isinstance(result_path, str) and result_path.lower().endswith(".geojson"):
            return result_path
        quoted = re.search(r"['\"]([^'\"]+\.geojson)['\"]", text)
        filename = quoted.group(1) if quoted else f"{layer}_{suffix}.geojson"
        if filename.startswith("/"):
            return filename
        return f"/home/user/Desktop/{seed.seed_id}/data/{filename}"

    def _guess_vector_export_path(
        self,
        text: str,
        pkg: dict[str, Any],
        seed: SeedRecord,
        *,
        default_name: str,
    ) -> str:
        expected = pkg.get("expected") if isinstance(pkg.get("expected"), dict) else {}
        if isinstance(expected, dict):
            for key in ("output_layer", "export_vm_path", "output_vm_path", "result_vm_path"):
                value = expected.get(key)
                if isinstance(value, str) and value.lower().endswith((".gpkg", ".geojson", ".shp")):
                    return value
            file_exists = expected.get("file_exists")
            if isinstance(file_exists, list):
                for value in file_exists:
                    if isinstance(value, str) and value.lower().endswith((".gpkg", ".geojson", ".shp")):
                        return value
        result_path = pkg.get("result_vm_path")
        if isinstance(result_path, str) and result_path.lower().endswith((".gpkg", ".geojson", ".shp")):
            return result_path
        quoted = re.search(r"['\"]([^'\"]+\.(?:gpkg|geojson|shp))['\"]", text)
        filename = quoted.group(1) if quoted else default_name
        if filename.startswith("/"):
            return filename
        return f"/home/user/Desktop/{seed.seed_id}/{filename}"

    def is_tool_chain_compatible_with_seed(self, seed: SeedRecord, chain: dict[str, Any]) -> bool:
        tools = chain.get("tools", []) if isinstance(chain, dict) else []
        names = {
            str(tool.get("name", "") or "").lower()
            for tool in tools
            if isinstance(tool, dict)
        }
        modes = {
            str(tool.get("mode", "") or "").lower()
            for tool in tools
            if isinstance(tool, dict)
        }
        if not names:
            return False

        # These are useful QGIS capabilities, but the current CLI registry does
        # not expose them as atomic operations. In rollout they expand into long
        # Layer Properties / Attributes Form dialog sessions and often exhaust
        # the step budget before producing a persistent result.
        deep_gui_only = {
            "configure_layer_label_field",
            "apply_label_text_buffer",
            "configure_label_background",
            "configure_layer_attributes_form",
            "configure_attribute_form_widget",
            "configure_attribute_form_relation",
            "open_layer_properties_tab",
            "open_layer_attribute_table_with_filter",
            "apply_expression_filter",
            "select_features_by_attribute_table",
            "sync_layout_map_extent",
            "add_cartographic_elements",
            "duplicate_layout",
            "set_layout_map_scale",
            "insert_layout_expression_variable",
            "add_dynamic_text_label",
        }
        if names.intersection(deep_gui_only):
            return False

        cli_tools = {tool["name"].lower() for tool in self.get_cli_registry() if "name" in tool}
        cli_backed = names.intersection(cli_tools)
        if not cli_backed:
            return False

        return bool(modes.intersection({"cli"}) or cli_backed)

    def get_seed_fallback_tool_chains(self, seed: SeedRecord) -> list[dict[str, Any]]:
        return [
            {
                "score": 8,
                "task_hint": "Inspect an existing layout and export it as a QGIS-native artifact.",
                "tools": [
                    {
                        "name": "qgis_layout_info",
                        "description": "Inspect a named print layout through CLI-Anything.",
                        "mode": "cli",
                        "usage": 'cli-anything-qgis --json --project {project_path} layout info "{layout_name}"',
                    },
                    {
                        "name": "qgis_export_pdf",
                        "description": "Export a named print layout to PDF through CLI-Anything.",
                        "mode": "cli",
                        "usage": 'cli-anything-qgis --json --project {project_path} export pdf {output_pdf} --layout "{layout_name}" --dpi {dpi} --overwrite',
                    },
                ],
            },
            {
                "score": 8,
                "task_hint": "Add a simple label to an existing print layout and save the project.",
                "tools": [
                    {
                        "name": "qgis_layout_list",
                        "description": "List existing print layouts through CLI-Anything.",
                        "mode": "cli",
                        "usage": "cli-anything-qgis --json --project {project_path} layout list",
                    },
                    {
                        "name": "qgis_layout_add_label",
                        "description": "Add a label item to a print layout through CLI-Anything.",
                        "mode": "cli",
                        "usage": 'cli-anything-qgis --sync-gui --json --project {project_path} layout add-label --layout "{layout_name}" --text "{text}" --x {x} --y {y} --width {width} --height {height} --font-size {font_size}',
                    },
                    {
                        "name": "qgis_project_save",
                        "description": "Save the project through CLI-Anything.",
                        "mode": "cli",
                        "usage": "cli-anything-qgis --sync-gui --json --project {project_path} project save {output_project_path}",
                    },
                ],
            },
            {
                "score": 7,
                "task_hint": "Inspect project layers and export a current layout image for review.",
                "tools": [
                    {
                        "name": "qgis_layer_list",
                        "description": "List layers in the project through CLI-Anything.",
                        "mode": "cli",
                        "usage": "cli-anything-qgis --json --project {project_path} layer list",
                    },
                    {
                        "name": "qgis_export_image",
                        "description": "Export a named print layout to an image through CLI-Anything.",
                        "mode": "cli",
                        "usage": 'cli-anything-qgis --json --project {project_path} export image {output_image} --layout "{layout_name}" --dpi {dpi} --overwrite',
                    },
                ],
            },
            {
                "score": 7,
                "task_hint": "Update project CRS and save the QGIS project.",
                "tools": [
                    {
                        "name": "qgis_project_info",
                        "description": "Inspect project metadata through CLI-Anything.",
                        "mode": "cli",
                        "usage": "cli-anything-qgis --json --project {project_path} project info",
                    },
                    {
                        "name": "qgis_project_set_crs",
                        "description": "Set the project CRS through CLI-Anything.",
                        "mode": "cli",
                        "usage": "cli-anything-qgis --sync-gui --json --project {project_path} project set-crs {crs}",
                    },
                    {
                        "name": "qgis_project_save",
                        "description": "Save the project through CLI-Anything.",
                        "mode": "cli",
                        "usage": "cli-anything-qgis --sync-gui --json --project {project_path} project save {output_project_path}",
                    },
                ],
            },
        ]

    def allow_reuse_compatible_chains(self) -> bool:
        return True

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        filename = Path(seed.local_path).name
        pre_launch = []
        if seed.format in {"tgz", "tar.gz"}:
            pre_launch.append(
                f"rm -rf {paths['project_dir_vm_path']} && mkdir -p {paths['project_dir_vm_path']} && "
                f"tar xzf {paths['source_vm_path']} -C {paths['project_dir_vm_path']}"
            )
        return {
            "files_to_place": [{"resource_path": f"resources/{filename}", "path": paths["source_vm_path"]}],
            "app_launch": {
                "pre_launch": pre_launch,
                "command": ["qgis", "--noversioncheck", "--nologo", paths["launch_vm_path"]],
                "window_title": "QGIS",
            },
        }

    def build_seed_resource_spec(self, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        return {
            "local_path": f"resources/{Path(seed.local_path).name}",
            "vm_path": paths["source_vm_path"],
            "launch_vm_path": paths["launch_vm_path"],
            "format": seed.format,
        }
