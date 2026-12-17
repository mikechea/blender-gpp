import asyncio
import json

from blender_gpp.server import mcp

PRIMITIVE_TOOLS = {
    "reset_scene",
    "list_scene",
    "add_primitive",
    "transform",
    "duplicate",
    "delete",
    "set_material",
    "add_modifier",
    "render_views",
    "export_glb",
    "save_blend",
    "load_blend",
}


def call(name, arguments):
    return asyncio.run(mcp.call_tool(name, arguments))


def test_exposes_primitive_tools_without_exec_python():
    names = {tool.name for tool in asyncio.run(mcp.list_tools())}

    assert names == PRIMITIVE_TOOLS


def test_scene_errors_come_back_as_results_with_hints():
    result = call("transform", {"name": "ghost", "location": [0, 0, 1]})

    assert not result.is_error
    assert json.loads(result.content[0].text) == {"error": "no part named 'ghost'", "hint": "existing parts: none"}


def test_render_views_returns_png_image():
    call("add_primitive", {"kind": "cube", "name": "box", "size": [1, 1, 1]})

    result = call("render_views", {"resolution": 256})

    assert [c.type for c in result.content] == ["image"]
    assert result.content[0].mime_type == "image/png"
