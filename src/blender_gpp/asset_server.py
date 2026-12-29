"""Asset-request MCP server: one generate_asset tool over stdio.

A client of the primitive Blender MCP server, the same way the CLI is.
Models and the Blender connection are inputs so tests can pass scripted
fakes and the in-process primitive server.
"""

from __future__ import annotations

import sys
from typing import Any

from dotenv import load_dotenv
from mcp import StdioServerParameters
from mcp.server.mcpserver import Image, MCPServer

from blender_gpp.asset_request import RoleModels, RunResult, Settings, request_asset
from blender_gpp.blender import BlenderServer
from blender_gpp.models import DEFAULT_MODEL, load_role_models

INSTRUCTIONS = """Turn a text prompt into a low-poly hard-surface 3D asset.
Call generate_asset with the prompt. The result is a comparison of the first
pass and the final asset: two contact-sheet images, both .glb paths, both
critique scores, the stop reason, spend, and the run folder."""


def build_asset_server(*, models: RoleModels, settings: Settings, blender: BlenderServer) -> MCPServer:
    mcp = MCPServer("blender-gpp-asset", instructions=INSTRUCTIONS)

    @mcp.tool()
    async def generate_asset(prompt: str) -> list[Image | dict[str, Any]]:
        """Turn a prompt into a 3D asset. Returns first-pass and final contact sheets plus comparison JSON."""
        result = await request_asset(prompt, settings, models, blender)
        return comparison_content(result)

    return mcp


def comparison_content(result: RunResult) -> list[Image | dict[str, Any]]:
    content: list[Image | dict[str, Any]] = []
    if result.first_views is not None:
        content.append(Image(path=result.first_views))
    if result.final_views is not None:
        content.append(Image(path=result.final_views))
    content.append(
        {
            "stop_reason": result.stop_reason,
            "spend": result.spend,
            "first_score": result.first_score,
            "final_score": result.best_score,
            "first_glb": str(result.first_glb) if result.first_glb else None,
            "final_glb": str(result.final_glb) if result.final_glb else None,
            "first_views": str(result.first_views) if result.first_views else None,
            "final_views": str(result.final_views) if result.final_views else None,
            "run_folder": str(result.run_folder),
            "error": result.error,
        }
    )
    return content


def default_blender() -> StdioServerParameters:
    return StdioServerParameters(command=sys.executable, args=["-m", "blender_gpp.server"])


def main() -> None:
    load_dotenv()
    models = load_role_models(DEFAULT_MODEL, DEFAULT_MODEL, DEFAULT_MODEL)
    mcp = build_asset_server(models=models, settings=Settings(), blender=default_blender())
    mcp.run()


if __name__ == "__main__":
    main()
