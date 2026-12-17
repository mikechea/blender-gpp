"""Scene operations behind the Blender MCP primitive tools.

Conventions: 1 unit = 1 meter, Z-up, angles in degrees. Every part's origin is
its bottom-center, so `location` is where the part rests, and object scale stays
1 because sizes are baked into the mesh.
"""

from __future__ import annotations

import contextlib
import difflib
import io
import math
import tempfile
from pathlib import Path
from typing import Literal

import bpy
from mathutils import Matrix, Vector

PrimitiveKind = Literal["cube", "cylinder", "cone", "sphere", "plane", "torus"]
ModifierKind = Literal["bevel", "decimate", "boolean", "array", "subdivision"]
BooleanOperation = Literal["union", "difference", "intersect"]

PRIMITIVE_KINDS = ("cube", "cylinder", "cone", "sphere", "plane", "torus")
MODIFIER_KINDS = ("bevel", "decimate", "boolean", "array", "subdivision")
BOOLEAN_OPERATIONS = ("union", "difference", "intersect")


class SceneError(Exception):
    def __init__(self, error: str, hint: str = "") -> None:
        super().__init__(error)
        self.error = error
        self.hint = hint

    def to_dict(self) -> dict:
        return {"error": self.error, "hint": self.hint}


def _round(values) -> list[float]:
    return [round(float(v), 3) for v in values]


def _parts() -> list[bpy.types.Object]:
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]


def _part_names() -> list[str]:
    return sorted(o.name for o in _parts())


def _get(name: str) -> bpy.types.Object:
    obj = bpy.data.objects.get(name)
    if obj is not None and obj.type == "MESH":
        return obj
    names = _part_names()
    close = difflib.get_close_matches(name, names, n=1)
    hint = f"did you mean {close[0]!r}? " if close else ""
    hint += f"existing parts: {', '.join(names) or 'none'}"
    raise SceneError(f"no part named {name!r}", hint)


def _vec3(value, label: str) -> Vector:
    if value is None or len(value) != 3:
        raise SceneError(f"{label} must be 3 numbers [x, y, z]", f"got {value!r}")
    return Vector([float(v) for v in value])


def _mesh_extent(obj: bpy.types.Object) -> Vector:
    coords = [v.co for v in obj.data.vertices]
    return Vector(
        [max(c[i] for c in coords) - min(c[i] for c in coords) for i in range(3)]
    )


def _set_size(obj: bpy.types.Object, size) -> None:
    size = _vec3(size, "size")
    extent = _mesh_extent(obj)
    factors = []
    for axis in range(3):
        if extent[axis] < 1e-9:
            factors.append(1.0)
        elif size[axis] <= 0:
            raise SceneError("size values must be positive", f"got {list(size)}")
        else:
            factors.append(size[axis] / extent[axis])
    obj.data.transform(Matrix.Diagonal((*factors, 1.0)))
    obj.data.update()


def _set_rotation(obj: bpy.types.Object, rotation_deg) -> None:
    obj.rotation_euler = [math.radians(v) for v in _vec3(rotation_deg, "rotation_deg")]


def _evaluated_bounds(obj: bpy.types.Object) -> tuple[Vector, Vector, int]:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        world = [evaluated.matrix_world @ v.co for v in mesh.vertices]
        polys = len(mesh.polygons)
    finally:
        evaluated.to_mesh_clear()
    if not world:
        return obj.location.copy(), obj.location.copy(), 0
    lo = Vector([min(c[i] for c in world) for i in range(3)])
    hi = Vector([max(c[i] for c in world) for i in range(3)])
    return lo, hi, polys


def _modifier_params(mod: bpy.types.Modifier) -> dict:
    match mod.type:
        case "BEVEL":
            return {"kind": "bevel", "width": round(mod.width, 3), "segments": mod.segments}
        case "DECIMATE":
            return {"kind": "decimate", "ratio": round(mod.ratio, 3)}
        case "ARRAY":
            return {"kind": "array", "count": mod.count, "offset": _round(mod.constant_offset_displace)}
        case "SUBSURF":
            return {"kind": "subdivision", "levels": mod.levels}
    return {"kind": mod.type.lower()}


def _describe(obj: bpy.types.Object) -> dict:
    lo, hi, polys = _evaluated_bounds(obj)
    return {
        "name": obj.name,
        "kind": obj.get("kind", "mesh"),
        "location": _round(obj.location),
        "rotation_deg": _round(math.degrees(a) for a in obj.rotation_euler),
        "size": _round(_mesh_extent(obj)),
        "color": obj.get("color"),
        "modifiers": [_modifier_params(m) for m in obj.modifiers],
        "polys": polys,
        "bounds_min": _round(lo),
        "bounds_max": _round(hi),
    }


def reset_scene() -> dict:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return {"ok": True}


def list_scene() -> dict:
    parts = [_describe(o) for o in sorted(_parts(), key=lambda o: o.name)]
    result: dict = {"parts": parts, "count": len(parts)}
    if parts:
        result["bounds_min"] = [min(p["bounds_min"][i] for p in parts) for i in range(3)]
        result["bounds_max"] = [max(p["bounds_max"][i] for p in parts) for i in range(3)]
        result["polys"] = sum(p["polys"] for p in parts)
    return result


def add_primitive(
    kind: str,
    name: str,
    size,
    location=(0.0, 0.0, 0.0),
    rotation_deg=(0.0, 0.0, 0.0),
    segments: int = 12,
) -> dict:
    if kind not in PRIMITIVE_KINDS:
        raise SceneError(f"unknown primitive kind {kind!r}", f"use one of: {', '.join(PRIMITIVE_KINDS)}")
    if not name or len(name) > 60:
        raise SceneError("name must be 1-60 characters", "use a short descriptive name like 'tower'")
    if name in bpy.data.objects:
        raise SceneError(f"a part named {name!r} already exists", "pick a new name, or use transform to change the existing part")
    if not 3 <= segments <= 64:
        raise SceneError("segments must be between 3 and 64", "low-poly assets usually use 6-16")
    size, location = _vec3(size, "size"), _vec3(location, "location")
    _vec3(rotation_deg, "rotation_deg")

    origin = (0.0, 0.0, 0.0)
    match kind:
        case "cube":
            bpy.ops.mesh.primitive_cube_add(size=1, location=origin)
        case "cylinder":
            bpy.ops.mesh.primitive_cylinder_add(vertices=segments, radius=0.5, depth=1, location=origin)
        case "cone":
            bpy.ops.mesh.primitive_cone_add(vertices=segments, radius1=0.5, radius2=0, depth=1, location=origin)
        case "sphere":
            bpy.ops.mesh.primitive_uv_sphere_add(
                segments=segments, ring_count=max(3, segments // 2), radius=0.5, location=origin
            )
        case "plane":
            bpy.ops.mesh.primitive_plane_add(size=1, location=origin)
        case "torus":
            bpy.ops.mesh.primitive_torus_add(
                major_segments=segments,
                minor_segments=max(3, segments // 2),
                major_radius=0.375,
                minor_radius=0.125,
                location=origin,
            )

    obj = bpy.context.active_object
    obj.name = obj.data.name = name
    obj["kind"] = kind
    min_z = min(v.co.z for v in obj.data.vertices)
    obj.data.transform(Matrix.Translation((0.0, 0.0, -min_z)))
    _set_size(obj, size)
    obj.location = location
    _set_rotation(obj, rotation_deg)
    return _describe(obj)


def transform(name: str, location=None, rotation_deg=None, size=None) -> dict:
    obj = _get(name)
    if location is None and rotation_deg is None and size is None:
        raise SceneError("nothing to change", "pass at least one of location, rotation_deg, size")
    if size is not None:
        _set_size(obj, size)
    if location is not None:
        obj.location = _vec3(location, "location")
    if rotation_deg is not None:
        _set_rotation(obj, rotation_deg)
    return _describe(obj)


def duplicate(name: str, new_name: str, offset=(0.0, 0.0, 0.0)) -> dict:
    obj = _get(name)
    if new_name in bpy.data.objects:
        raise SceneError(f"a part named {new_name!r} already exists", "pick a new name")
    copy = obj.copy()
    copy.data = obj.data.copy()
    copy.name = copy.data.name = new_name
    bpy.context.scene.collection.objects.link(copy)
    copy.location = obj.location + _vec3(offset, "offset")
    return _describe(copy)


def delete(name: str) -> dict:
    obj = _get(name)
    bpy.data.objects.remove(obj, do_unlink=True)
    return {"deleted": name, "remaining": _part_names()}


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _parse_hex(color: str) -> tuple[float, float, float]:
    value = color.strip().lstrip("#")
    if len(value) != 6:
        raise SceneError(f"invalid color {color!r}", "use a hex color like '#c0392b'")
    try:
        rgb = [int(value[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    except ValueError:
        raise SceneError(f"invalid color {color!r}", "use a hex color like '#c0392b'") from None
    return tuple(_srgb_to_linear(c) for c in rgb)


def set_material(name: str, color: str, roughness: float = 0.6) -> dict:
    obj = _get(name)
    linear = _parse_hex(color)
    if not 0 <= roughness <= 1:
        raise SceneError("roughness must be between 0 and 1", f"got {roughness}")
    mat = bpy.data.materials.get(f"{name}_mat") or bpy.data.materials.new(f"{name}_mat")
    mat.diffuse_color = (*linear, 1.0)
    mat.roughness = roughness
    if mat.node_tree and (bsdf := mat.node_tree.nodes.get("Principled BSDF")):
        bsdf.inputs["Base Color"].default_value = (*linear, 1.0)
        bsdf.inputs["Roughness"].default_value = roughness
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    obj["color"] = "#" + color.strip().lstrip("#").lower()
    return _describe(obj)


def add_modifier(
    name: str,
    kind: str,
    width: float | None = None,
    segments: int | None = None,
    ratio: float | None = None,
    operation: str | None = None,
    target: str | None = None,
    count: int | None = None,
    offset=None,
    levels: int | None = None,
) -> dict:
    obj = _get(name)
    if kind not in MODIFIER_KINDS:
        raise SceneError(f"unknown modifier kind {kind!r}", f"use one of: {', '.join(MODIFIER_KINDS)}")
    if kind == "boolean":
        return _apply_boolean(obj, operation or "difference", target)

    blender_type = {"bevel": "BEVEL", "decimate": "DECIMATE", "array": "ARRAY", "subdivision": "SUBSURF"}[kind]
    mod = obj.modifiers.get(kind) or obj.modifiers.new(kind, blender_type)
    match kind:
        case "bevel":
            width = 0.05 if width is None else width
            segments = 1 if segments is None else segments
            if width <= 0 or not 1 <= segments <= 8:
                raise SceneError("bevel needs width > 0 and segments 1-8", "a small chamfer is width=0.05, segments=1")
            mod.width, mod.segments = width, segments
        case "decimate":
            if ratio is None or not 0 < ratio <= 1:
                raise SceneError("decimate needs ratio in (0, 1]", "ratio=0.5 keeps about half the faces")
            mod.ratio = ratio
        case "array":
            if count is None or count < 2 or offset is None:
                raise SceneError("array needs count >= 2 and offset [x, y, z]", "offset is the distance in meters between copies")
            mod.count = count
            mod.use_relative_offset = False
            mod.use_constant_offset = True
            mod.constant_offset_displace = _vec3(offset, "offset")
        case "subdivision":
            if levels is None or not 1 <= levels <= 3:
                raise SceneError("subdivision needs levels 1-3", "levels=1 rounds edges slightly")
            mod.levels = mod.render_levels = levels
    return _describe(obj)


def _apply_boolean(obj: bpy.types.Object, operation: str, target: str | None) -> dict:
    if operation not in BOOLEAN_OPERATIONS:
        raise SceneError(f"unknown boolean operation {operation!r}", f"use one of: {', '.join(BOOLEAN_OPERATIONS)}")
    if not target:
        raise SceneError("boolean needs a target part", "target is the part to cut with or merge in")
    cutter = _get(target)
    if cutter == obj:
        raise SceneError("boolean target must be a different part", f"{obj.name!r} cannot target itself")
    mod = obj.modifiers.new("boolean", "BOOLEAN")
    mod.object = cutter
    mod.operation = operation.upper()
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(cutter, do_unlink=True)
    return {**_describe(obj), "removed_target": target}


_VIEWS = (
    ("front (-Y)", (math.radians(90), 0.0, 0.0), Vector((0, -1, 0))),
    ("right (+X)", (math.radians(90), 0.0, math.radians(90)), Vector((1, 0, 0))),
    ("top (+Z)", (0.0, 0.0, 0.0), Vector((0, 0, 1))),
    ("3/4", None, Vector((1, -1, 0.8)).normalized()),
)


def _configure_render(tile: int) -> None:
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = scene.render.resolution_y = tile
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.color_type = "MATERIAL"
    shading.show_object_outline = True
    shading.show_cavity = True
    if scene.world is None:
        scene.world = bpy.data.worlds.new("preview")
    scene.world.color = (0.62, 0.66, 0.7)


def render_views(path: str | None = None, resolution: int = 1024) -> str:
    from PIL import Image, ImageDraw

    parts = _parts()
    if not parts:
        raise SceneError("scene is empty", "add a primitive before rendering")
    if not 256 <= resolution <= 2048:
        raise SceneError("resolution must be 256-2048", "1024 gives four 512px views")

    bounds = [_evaluated_bounds(o) for o in parts]
    lo = Vector([min(b[0][i] for b in bounds) for i in range(3)])
    hi = Vector([max(b[1][i] for b in bounds) for i in range(3)])
    center = (lo + hi) / 2
    extent = max(max(hi - lo), 0.01)
    radius = max((hi - lo).length / 2, 0.01)

    tile = resolution // 2
    _configure_render(tile)
    scene = bpy.context.scene
    out = Path(path) if path else Path(tempfile.mkdtemp()) / "views.png"
    out.parent.mkdir(parents=True, exist_ok=True)

    sheet = Image.new("RGB", (tile * 2, tile * 2))
    draw = ImageDraw.Draw(sheet)
    with tempfile.TemporaryDirectory() as tmp:
        for index, (label, rotation, direction) in enumerate(_VIEWS):
            cam_data = bpy.data.cameras.new("_preview_cam")
            cam = bpy.data.objects.new("_preview_cam", cam_data)
            scene.collection.objects.link(cam)
            try:
                if rotation is None:
                    distance = radius / math.sin(cam_data.angle / 2) * 1.1
                    cam.location = center + direction * distance
                    cam.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
                else:
                    distance = radius * 4
                    cam_data.type = "ORTHO"
                    cam_data.ortho_scale = extent * 1.3
                    cam.location = center + direction * distance
                    cam.rotation_euler = rotation
                cam_data.clip_end = distance + radius * 4
                scene.camera = cam
                scene.render.filepath = str(Path(tmp) / f"view{index}.png")
                bpy.ops.render.render(write_still=True)
                with Image.open(scene.render.filepath) as view:
                    sheet.paste(view.convert("RGB"), ((index % 2) * tile, (index // 2) * tile))
            finally:
                bpy.data.objects.remove(cam, do_unlink=True)
                bpy.data.cameras.remove(cam_data)
            x, y = (index % 2) * tile + 8, (index // 2) * tile + 8
            draw.rectangle((x - 4, y - 4, x + 7 * len(label) + 4, y + 14), fill=(20, 20, 20))
            draw.text((x, y), label, fill=(255, 255, 255))
    sheet.save(out)
    return str(out)


def export_glb(path: str) -> dict:
    if not _parts():
        raise SceneError("scene is empty", "add parts before exporting")
    out = Path(path)
    if out.suffix.lower() != ".glb":
        raise SceneError("export path must end in .glb", f"got {path!r}")
    out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(filepath=str(out), export_format="GLB", export_apply=True, export_cameras=False)
    return {"path": str(out), "bytes": out.stat().st_size}


def save_blend(path: str) -> dict:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out), copy=True)
    return {"path": str(out)}


def load_blend(path: str) -> dict:
    if not Path(path).is_file():
        raise SceneError(f"no .blend file at {path!r}", "use a path previously passed to save_blend")
    bpy.ops.wm.open_mainfile(filepath=str(path))
    return list_scene()


def exec_python(code: str) -> dict:
    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer):
            exec(code, {"bpy": bpy, "Vector": Vector, "math": math})
    except Exception as exc:
        raise SceneError(f"{type(exc).__name__}: {exc}", "fix the code and retry") from None
    return {"stdout": buffer.getvalue()[-4000:]}
