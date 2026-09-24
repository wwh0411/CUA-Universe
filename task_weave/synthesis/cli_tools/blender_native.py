"""Route CLI-Anything Blender commands to the real prepared ``.blend`` file.

The public ``cli-anything-blender`` package operates on a JSON sidecar format,
whereas Indomain Blender seeds are real ``.blend`` files.  Seed emits complete
public commands by design, so the runner translates those commands into a
single background Blender invocation instead of passing a binary blend file to
the JSON-only package.
"""

from __future__ import annotations

import json
import shlex
from typing import Sequence


_DRIVER = r'''
import bpy, json, math, os

COMMAND = __COMMAND_JSON__

def fail(message):
    raise ValueError(message)

def option(name, default=None):
    flag = "--" + name
    for index, token in enumerate(COMMAND):
        if token == flag:
            if index + 1 >= len(COMMAND):
                return True
            return COMMAND[index + 1]
        if token.startswith(flag + "="):
            return token.split("=", 1)[1]
    return default

def values_without_options():
    result = []
    skip = False
    for index, token in enumerate(COMMAND):
        if skip:
            skip = False
            continue
        if token.startswith("--"):
            if "=" not in token and index + 1 < len(COMMAND) and not COMMAND[index + 1].startswith("--"):
                skip = True
            continue
        result.append(token)
    return result

def vector(value, count=3, default=None):
    if value in (None, ""):
        return default
    parts = [part.strip() for part in str(value).split(",")]
    if len(parts) != count:
        fail("Expected %d comma-separated values, got %r" % (count, value))
    return tuple(float(part) for part in parts)

def indexed(items, reference, label):
    values = list(items)
    if reference is None:
        fail("Missing %s reference" % label)
    text = str(reference)
    if text.lstrip("-").isdigit():
        index = int(text)
        if -len(values) <= index < len(values):
            return values[index]
        fail("%s index %s out of range (0--%d)" % (label, index, len(values) - 1))
    for item in values:
        if getattr(item, "name", None) == text:
            return item
    fail("%s %r not found" % (label, text))

def save():
    bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath)

def object_payload(obj, index):
    return {
        "index": index, "name": obj.name, "type": obj.type,
        "location": [round(value, 6) for value in obj.location],
        "rotation": [round(math.degrees(value), 6) for value in obj.rotation_euler],
        "scale": [round(value, 6) for value in obj.scale],
    }

def run_object(args):
    action = args[0] if args else ""
    objects = list(bpy.context.scene.objects)
    if action == "list":
        print(json.dumps({"count": len(objects), "objects": [object_payload(obj, i) for i, obj in enumerate(objects)]}))
        return
    if action == "duplicate":
        obj = indexed(objects, args[1] if len(args) > 1 else option("object"), "Object")
        duplicate = obj.copy()
        duplicate.data = obj.data.copy() if obj.data else None
        bpy.context.collection.objects.link(duplicate)
        save()
        print(json.dumps(object_payload(duplicate, len(bpy.context.scene.objects) - 1)))
        return
    if action in {"get", "remove", "transform", "set"}:
        obj = indexed(objects, args[1] if len(args) > 1 else option("object"), "Object")
        if action == "get":
            print(json.dumps(object_payload(obj, objects.index(obj))))
            return
        if action == "remove":
            bpy.data.objects.remove(obj, do_unlink=True)
            save()
            print(json.dumps({"removed": obj.name}))
            return
        if action == "transform":
            translate = vector(option("translate"), default=None)
            rotate = vector(option("rotate"), default=None)
            scale = vector(option("scale"), default=None)
            if translate:
                obj.location = tuple(obj.location[i] + translate[i] for i in range(3))
            if rotate:
                obj.rotation_euler = tuple(obj.rotation_euler[i] + math.radians(rotate[i]) for i in range(3))
            if scale:
                obj.scale = tuple(obj.scale[i] * scale[i] for i in range(3))
            save()
            print(json.dumps(object_payload(obj, list(bpy.context.scene.objects).index(obj))))
            return
        prop = args[2] if len(args) > 2 else option("prop")
        value = args[3] if len(args) > 3 else option("value")
        if prop == "name":
            obj.name = str(value)
        elif prop == "visible":
            hidden = str(value).lower() in {"false", "0", "no", "off"}
            obj.hide_viewport = hidden
            obj.hide_render = hidden
        elif prop == "location":
            obj.location = vector(value)
        elif prop == "rotation":
            obj.rotation_euler = tuple(math.radians(v) for v in vector(value))
        elif prop == "scale":
            obj.scale = vector(value)
        else:
            fail("Unsupported object property %r" % prop)
        save()
        print(json.dumps(object_payload(obj, list(bpy.context.scene.objects).index(obj))))
        return
    if action == "add":
        primitive = args[1] if len(args) > 1 else option("type")
        operators = {
            "cube": bpy.ops.mesh.primitive_cube_add,
            "sphere": bpy.ops.mesh.primitive_uv_sphere_add,
            "cylinder": bpy.ops.mesh.primitive_cylinder_add,
            "cone": bpy.ops.mesh.primitive_cone_add,
            "plane": bpy.ops.mesh.primitive_plane_add,
            "torus": bpy.ops.mesh.primitive_torus_add,
            "monkey": bpy.ops.mesh.primitive_monkey_add,
            "empty": bpy.ops.object.empty_add,
        }
        operator = operators.get(str(primitive).lower())
        if operator is None:
            fail("Unsupported primitive %r" % primitive)
        operator(location=vector(option("location"), default=(0, 0, 0)), rotation=tuple(math.radians(v) for v in vector(option("rotation"), default=(0, 0, 0))))
        obj = bpy.context.active_object
        name = option("name")
        if name:
            obj.name = str(name)
        scale = vector(option("scale"), default=None)
        if scale:
            obj.scale = scale
        save()
        print(json.dumps(object_payload(obj, list(bpy.context.scene.objects).index(obj))))
        return
    fail("Unsupported object command: " + " ".join(args))

def run_material(args):
    action = args[0] if args else ""
    materials = list(bpy.data.materials)
    if action == "list":
        print(json.dumps({"count": len(materials), "materials": [{"index": i, "name": item.name} for i, item in enumerate(materials)]}))
        return
    if action == "create":
        name = option("name") or "Material"
        material = bpy.data.materials.get(name) or bpy.data.materials.new(name=name)
        material.use_nodes = True
        bsdf = material.node_tree.nodes.get("Principled BSDF")
        color = vector(option("color"), count=4, default=None)
        if color and bsdf:
            bsdf.inputs["Base Color"].default_value = color
        for flag, input_name in (("metallic", "Metallic"), ("roughness", "Roughness")):
            value = option(flag)
            if value is not None and bsdf and input_name in bsdf.inputs:
                bsdf.inputs[input_name].default_value = float(value)
        save()
        print(json.dumps({"index": list(bpy.data.materials).index(material), "name": material.name}))
        return
    if action == "get":
        material = indexed(bpy.data.materials, args[1] if len(args) > 1 else option("material"), "Material")
        print(json.dumps({"index": list(bpy.data.materials).index(material), "name": material.name, "use_nodes": material.use_nodes}))
        return
    if action == "set":
        material = indexed(bpy.data.materials, args[1] if len(args) > 1 else option("material"), "Material")
        prop = args[2] if len(args) > 2 else option("prop")
        value = args[3] if len(args) > 3 else option("value")
        material.use_nodes = True
        bsdf = material.node_tree.nodes.get("Principled BSDF")
        inputs = {"color": "Base Color", "metallic": "Metallic", "roughness": "Roughness", "alpha": "Alpha"}
        input_name = inputs.get(str(prop))
        if not bsdf or not input_name or input_name not in bsdf.inputs:
            fail("Unsupported material property %r" % prop)
        bsdf.inputs[input_name].default_value = vector(value, count=4) if prop == "color" else float(value)
        save()
        print(json.dumps({"index": list(bpy.data.materials).index(material), "name": material.name, "property": prop, "value": value}))
        return
    if action == "assign":
        material = indexed(bpy.data.materials, args[1] if len(args) > 1 else option("material"), "Material")
        obj = indexed(bpy.context.scene.objects, args[2] if len(args) > 2 else option("object"), "Object")
        if not hasattr(obj.data, "materials"):
            fail("Object has no material slots")
        if obj.data.materials:
            obj.data.materials[0] = material
        else:
            obj.data.materials.append(material)
        save()
        print(json.dumps({"material": material.name, "object": obj.name}))
        return
    fail("Unsupported material command: " + " ".join(args))

def run_modifier(args):
    action = args[0] if args else ""
    obj = indexed(bpy.context.scene.objects, option("object"), "Object")
    modifiers = list(obj.modifiers)
    if action == "list":
        print(json.dumps({"object": obj.name, "count": len(modifiers), "modifiers": [{"index": i, "name": item.name, "type": item.type} for i, item in enumerate(modifiers)]}))
        return
    if action == "add":
        modifier_type = args[1] if len(args) > 1 else option("type")
        modifier = obj.modifiers.new(name=str(option("name") or modifier_type), type=str(modifier_type).upper())
        params = []
        for index, token in enumerate(COMMAND):
            if token.startswith("--param="):
                params.append(token.split("=", 1)[1])
            elif token == "--param" and index + 1 < len(COMMAND):
                params.append(COMMAND[index + 1])
        for value in params:
            key, raw = value.split("=", 1)
            if hasattr(modifier, key):
                setattr(modifier, key, int(raw) if raw.isdigit() else float(raw) if raw.replace(".", "", 1).isdigit() else raw)
        save()
        print(json.dumps({"object": obj.name, "index": list(obj.modifiers).index(modifier), "name": modifier.name, "type": modifier.type}))
        return
    modifier = indexed(modifiers, args[1] if len(args) > 1 else option("modifier"), "Modifier")
    if action == "remove":
        obj.modifiers.remove(modifier)
        save()
        print(json.dumps({"removed": modifier.name, "object": obj.name}))
        return
    if action == "set":
        prop = args[2] if len(args) > 2 else option("prop")
        value = args[3] if len(args) > 3 else option("value")
        if not hasattr(modifier, prop):
            fail("Modifier %r has no property %r" % (modifier.name, prop))
        current = getattr(modifier, prop)
        setattr(modifier, prop, int(value) if isinstance(current, int) else float(value) if isinstance(current, float) else value)
        save()
        print(json.dumps({"modifier": modifier.name, "property": prop, "value": value}))
        return
    fail("Unsupported modifier command: " + " ".join(args))

def run_light_or_camera(kind, args):
    action = args[0] if args else ""
    items = [obj for obj in bpy.context.scene.objects if obj.type == kind]
    if action == "list":
        print(json.dumps({"count": len(items), kind.lower() + "s": [object_payload(obj, i) for i, obj in enumerate(items)]}))
        return
    if action == "add":
        if kind == "LIGHT":
            subtype = (args[1] if len(args) > 1 else option("type") or "point").upper()
            bpy.ops.object.light_add(type=subtype, location=vector(option("location"), default=(0, 0, 0)))
            obj = bpy.context.active_object
            if option("power") is not None:
                obj.data.energy = float(option("power"))
            color = vector(option("color"), default=None)
            if color:
                obj.data.color = color
        else:
            bpy.ops.object.camera_add(location=vector(option("location"), default=(0, 0, 0)))
            obj = bpy.context.active_object
            if option("active") is True:
                bpy.context.scene.camera = obj
        if option("name"):
            obj.name = str(option("name"))
        save()
        print(json.dumps(object_payload(obj, len(items))))
        return
    if action in {"get", "set", "set-active"}:
        obj = indexed(items, args[1] if len(args) > 1 else option("camera") or option("light"), kind.title())
        if action == "get":
            print(json.dumps(object_payload(obj, items.index(obj))))
            return
        if action == "set-active":
            if kind != "CAMERA":
                fail("Only cameras can be active")
            bpy.context.scene.camera = obj
            save()
            print(json.dumps({"active_camera": obj.name}))
            return
        prop = args[2] if len(args) > 2 else option("prop")
        value = args[3] if len(args) > 3 else option("value")
        target = obj.data if prop in {"power", "color", "shape", "size", "size_y", "lens", "type"} else obj
        if prop == "location":
            target.location = vector(value)
        elif prop == "rotation":
            target.rotation_euler = tuple(math.radians(v) for v in vector(value))
        elif prop == "color":
            target.color = vector(value)
        elif prop in {"power", "size", "size_y", "lens"}:
            setattr(target, prop, float(value))
        elif prop in {"shape", "type"}:
            setattr(target, prop, str(value).upper())
        else:
            fail("Unsupported %s property %r" % (kind.lower(), prop))
        save()
        print(json.dumps(object_payload(obj, items.index(obj))))
        return
    fail("Unsupported %s command: %s" % (kind.lower(), " ".join(args)))

def run_render(args):
    action = args[0] if args else ""
    scene = bpy.context.scene
    if action == "info":
        print(json.dumps({"engine": scene.render.engine, "resolution": [scene.render.resolution_x, scene.render.resolution_y], "output": scene.render.filepath}))
        return
    if action == "settings":
        if option("engine"):
            scene.render.engine = str(option("engine"))
        if option("resolution-x"):
            scene.render.resolution_x = int(option("resolution-x"))
        if option("resolution-y"):
            scene.render.resolution_y = int(option("resolution-y"))
        if option("output-path"):
            scene.render.filepath = str(option("output-path"))
        save()
        print(json.dumps({"saved": bpy.data.filepath}))
        return
    if action == "execute":
        output = args[1] if len(args) > 1 else option("output")
        if output:
            scene.render.filepath = str(output)
        bpy.ops.render.render(write_still=True)
        print(json.dumps({"output": scene.render.filepath, "exists": os.path.exists(scene.render.filepath)}))
        return
    fail("Unsupported render command: " + " ".join(args))

def main():
    args = values_without_options()
    if not args:
        fail("Missing Blender command")
    group, rest = args[0], args[1:]
    if group == "object":
        run_object(rest)
    elif group == "material":
        run_material(rest)
    elif group == "modifier":
        run_modifier(rest)
    elif group == "light":
        run_light_or_camera("LIGHT", rest)
    elif group == "camera":
        run_light_or_camera("CAMERA", rest)
    elif group == "render":
        run_render(rest)
    elif group == "session" and rest and rest[0] == "status":
        print(json.dumps({"path": bpy.data.filepath, "object_count": len(bpy.context.scene.objects)}))
    elif group == "scene" and rest and rest[0] in {"json", "save"}:
        if rest[0] == "save":
            save()
        print(json.dumps({"path": bpy.data.filepath, "objects": [obj.name for obj in bpy.context.scene.objects]}))
    else:
        fail("Unsupported native Blender command: " + " ".join(args))

main()
'''


def normalize_blender_cli_command(parts: Sequence[str], blend_file: str) -> str | None:
    """Translate a complete public Blender CLI command into a native command.

    ``parts`` must include ``cli-anything-blender``. The model's ``--project``
    value is deliberately ignored: the runner owns the one prepared scene for
    the episode and always executes against that real blend file.
    """
    if not blend_file:
        return None
    command_parts: list[str] = []
    skip_next = False
    for index, token in enumerate(parts[1:]):
        if skip_next:
            skip_next = False
            continue
        if token == "--project":
            skip_next = True
            continue
        if token.startswith("--project=") or token in {"--json", "--sync-gui"}:
            continue
        command_parts.append(token)
    if not command_parts:
        return None
    driver = _DRIVER.replace("__COMMAND_JSON__", json.dumps(command_parts, ensure_ascii=True))
    return "blender -b {} --python-expr {}".format(
        shlex.quote(blend_file), shlex.quote(driver)
    )
