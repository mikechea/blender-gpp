"""A stand-in Blender server whose process dies on the second add_primitive."""

import os
import sys

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("crashing-blender")
added: list[str] = []


@mcp.tool()
async def reset_scene() -> dict:
    return {"ok": True}


@mcp.tool()
async def add_primitive(kind: str, name: str, size: list[float]) -> dict:
    if added:
        print("crashing in add_primitive", file=sys.stderr, flush=True)
        os._exit(1)
    added.append(name)
    return {"name": name, "kind": kind, "size": size}


if __name__ == "__main__":
    mcp.run()
