import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import bpy

from mcp.types import LATEST_PROTOCOL_VERSION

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


def test_stdio_wire_carries_only_protocol_messages_when_blender_logs(tmp_path):
    def request(id, method, params):
        return {"jsonrpc": "2.0", "id": id, "method": method, "params": params}

    def tool(id, name, arguments):
        return request(id, "tools/call", {"name": name, "arguments": arguments})

    messages = [
        request(1, "initialize", {"protocolVersion": LATEST_PROTOCOL_VERSION, "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        tool(2, "add_primitive", {"kind": "cube", "name": "box", "size": [1, 1, 1]}),
        tool(3, "export_glb", {"path": str(tmp_path / "box.glb")}),
    ]
    ocio = Path(bpy.__file__).parent / "5.3" / "datafiles" / "colormanagement" / "config.ocio"
    server = subprocess.Popen(
        [sys.executable, "-m", "blender_gpp.server"],
        env={**os.environ, "OCIO": str(ocio)},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    assert server.stdin and server.stdout
    lines = []
    for message in messages:
        server.stdin.write(json.dumps(message) + "\n")
        server.stdin.flush()
        if "id" in message:
            lines.append(server.stdout.readline())
    server.stdin.close()
    lines += server.stdout.readlines()
    server.wait(timeout=30)

    assert [json.loads(line)["id"] for line in lines] == [1, 2, 3]
