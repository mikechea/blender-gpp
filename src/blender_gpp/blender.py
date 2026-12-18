"""Client side of the Blender MCP server, adapted for the build loop.

langchain-mcp-adapters requires mcp<2, so tools are adapted here. Every call
must stay on the event loop that opened the client: the server's bpy calls
are not thread-safe when it runs in-process.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterable
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

from langchain_core.tools import StructuredTool
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.mcpserver import MCPServer

BlenderServer = MCPServer | StdioServerParameters


class BlenderFailure(Exception):
    """The Blender server could not be reached or stopped responding."""


class Blender:
    def __init__(self, client: Client) -> None:
        self._client = client

    async def call(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call a tool. Tool errors come back as {"error", "hint"}; only a broken connection raises."""
        result = await self._invoke(name, arguments or {})
        text = "\n".join(c.text for c in result.content if c.type == "text")
        if result.is_error:
            return {"error": text, "hint": "check the arguments against the tool's schema"}
        return json.loads(text)

    async def render_views(self, save_path: Path, resolution: int = 1024) -> dict[str, Any]:
        """Render the 2x2 contact sheet to save_path; returns {"error", "hint"} on tool error."""
        result = await self._invoke("render_views", {"save_path": str(save_path), "resolution": resolution})
        text = "\n".join(c.text for c in result.content if c.type == "text")
        if result.is_error:
            return {"error": text, "hint": "check the arguments against the tool's schema"}
        if any(c.type == "image" for c in result.content):
            return {"path": str(save_path)}
        return json.loads(text)

    async def _invoke(self, name: str, arguments: dict[str, Any]):
        try:
            return await self._client.call_tool(name, arguments)
        except Exception as exc:
            raise BlenderFailure(f"{name}: {describe(exc)}") from exc

    async def tools(self, names: Iterable[str]) -> list[StructuredTool]:
        """The named server tools as LangChain tools, in the server's order."""
        wanted = set(names)
        try:
            listed = await self._client.list_tools()
        except Exception as exc:
            raise BlenderFailure(f"list_tools: {describe(exc)}") from exc
        return [self._adapt(t.name, t.description or "", t.input_schema) for t in listed.tools if t.name in wanted]

    def _adapt(self, name: str, description: str, schema: dict[str, Any]) -> StructuredTool:
        async def run(**arguments: Any) -> dict[str, Any]:
            return await self.call(name, arguments)

        return StructuredTool(name=name, description=description, args_schema=schema, coroutine=run)


@asynccontextmanager
async def connect(server: BlenderServer, server_log: Path) -> AsyncIterator[Blender]:
    """Connect in-process, or launch the server over stdio with its stderr in server_log."""
    async with AsyncExitStack() as stack:
        if isinstance(server, StdioServerParameters):
            client = Client(stdio_client(server, errlog=stack.enter_context(server_log.open("w"))))
        else:
            client = Client(server)
        try:
            await stack.enter_async_context(client)
        except Exception as exc:
            raise BlenderFailure(f"could not connect to the Blender server: {describe(exc)}") from exc
        yield Blender(client)


def root_exception(exc: BaseException) -> BaseException:
    """The first exception inside the groups the client's task group wraps errors in."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


def describe(exc: BaseException) -> str:
    exc = root_exception(exc)
    return f"{type(exc).__name__}: {exc}"
