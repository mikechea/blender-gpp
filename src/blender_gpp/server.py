"""Blender MCP server exposing primitive tools over stdio.

Tools are async on purpose: bpy is not thread-safe, so every call must run on
the event loop's thread instead of a worker pool.
"""

from __future__ import annotations

import os
from collections.abc import Callable

from mcp.server.mcpserver import Image, MCPServer

from blender_gpp.kinds import BooleanOperation, ModifierKind, PrimitiveKind
from blender_gpp.stdio import stdout_to_stderr

# Over stdio, fd 1 is the protocol wire, and Blender logs to it: at import when
# OCIO is set, and from add-ons such as the glTF exporter.
with stdout_to_stderr():
    from blender_gpp import scene
    from blender_gpp.scene import SceneError

INSTRUCTIONS = """Build low-poly hard-surface 3D assets in Blender.
Units are meters, Z is up, angles are degrees. Every part's location is its
bottom-center, so a part resting on the ground has location z=0 and a part
stacked on another has z equal to the lower part's bounds_max z.
Refer to parts by name. Errors come back as {"error", "hint"}; read the hint
and retry."""

mcp = MCPServer("blender-gpp", instructions=INSTRUCTIONS)


def _call(fn: Callable[..., dict], *args, **kwargs) -> dict:
    try:
        return fn(*args, **kwargs)
    except SceneError as exc:
        return exc.to_dict()


@mcp.tool()
async def reset_scene() -> dict:
    """Delete every part and start from an empty scene."""
    return _call(scene.reset_scene)


@mcp.tool()
async def list_scene() -> dict:
    """List every part with its kind, location, rotation, size, color, modifiers, poly count, and world bounds."""
    return _call(scene.list_scene)


@mcp.tool()
async def add_primitive(
    kind: PrimitiveKind,
    name: str,
    size: list[float],
    location: list[float] = [0.0, 0.0, 0.0],
    rotation_deg: list[float] = [0.0, 0.0, 0.0],
    segments: int = 12,
) -> dict:
    """Add a named part.

    size is [x, y, z] in meters (for a plane, z is ignored). location is the
    part's bottom-center. segments sets roundness for cylinder, cone, sphere,
    and torus; 6-16 suits low-poly.
    """
    return _call(scene.add_primitive, kind, name, size, location, rotation_deg, segments)


@mcp.tool()
async def transform(
    name: str,
    location: list[float] | None = None,
    rotation_deg: list[float] | None = None,
    size: list[float] | None = None,
) -> dict:
    """Move, rotate, or resize a part. Only the arguments you pass change; size is absolute [x, y, z] meters."""
    return _call(scene.transform, name, location, rotation_deg, size)


@mcp.tool()
async def duplicate(name: str, new_name: str, offset: list[float] = [0.0, 0.0, 0.0]) -> dict:
    """Copy a part, including its color and modifiers, shifted by offset meters."""
    return _call(scene.duplicate, name, new_name, offset)


@mcp.tool()
async def delete(name: str) -> dict:
    """Remove a part."""
    return _call(scene.delete, name)


@mcp.tool()
async def set_material(name: str, color: str, roughness: float = 0.6) -> dict:
    """Give a part a flat color as hex, e.g. '#c0392b'. roughness is 0 (glossy) to 1 (matte)."""
    return _call(scene.set_material, name, color, roughness)


@mcp.tool()
async def add_modifier(
    name: str,
    kind: ModifierKind,
    width: float | None = None,
    segments: int | None = None,
    ratio: float | None = None,
    operation: BooleanOperation | None = None,
    target: str | None = None,
    count: int | None = None,
    offset: list[float] | None = None,
    levels: int | None = None,
) -> dict:
    """Add or update a modifier on a part. Calling again with the same kind updates it.

    bevel: width (m), segments. decimate: ratio. array: count, offset [x,y,z] m
    between copies. subdivision: levels 1-3. boolean: target and operation
    (union, difference, intersect); applied immediately, and the target part
    is deleted.
    """
    return _call(
        scene.add_modifier, name, kind, width, segments, ratio, operation, target, count, offset, levels
    )


@mcp.tool()
async def render_views(resolution: int = 1024, save_path: str | None = None) -> Image | dict:
    """Render front, right, top, and 3/4 views as one labeled 2x2 contact sheet.

    The three axis views are orthographic at the same scale, so proportions
    can be compared across them.
    """
    try:
        return Image(path=scene.render_views(save_path, resolution))
    except SceneError as exc:
        return exc.to_dict()


@mcp.tool()
async def export_glb(path: str) -> dict:
    """Export the whole scene to a .glb file with modifiers applied."""
    return _call(scene.export_glb, path)


@mcp.tool()
async def save_blend(path: str) -> dict:
    """Save the scene to a .blend file so it can be restored later."""
    return _call(scene.save_blend, path)


@mcp.tool()
async def load_blend(path: str) -> dict:
    """Replace the scene with a previously saved .blend file."""
    return _call(scene.load_blend, path)


if os.environ.get("BLENDER_GPP_EXEC_PYTHON") == "1":

    @mcp.tool()
    async def exec_python(code: str) -> dict:
        """Run arbitrary Blender Python with `bpy` in scope. Returns captured stdout."""
        return _call(scene.exec_python, code)


def main() -> None:
    scene.reset_scene()
    mcp.run()
    # The transport diverts fd 1 only while serving; output still buffered in
    # sys.stdout flushes at exit, after fd 1 is back on the wire.
    os.dup2(2, 1)


if __name__ == "__main__":
    main()
