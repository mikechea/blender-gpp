from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.tool import ToolCall
from langchain_core.tools import StructuredTool

from blender_gpp import prompts
from blender_gpp.critic import Issue
from blender_gpp.spec import Spec

BUILDER_TOOLS = ("add_primitive", "transform", "duplicate", "delete", "set_material", "add_modifier", "list_scene")


def is_tool_error(result: dict[str, Any]) -> bool:
    return "error" in result


async def build(
    model: BaseChatModel,
    tools: list[StructuredTool],
    prompt: str,
    spec: Spec,
    max_tool_calls: int,
    calls: list[dict[str, Any]],
    on_response: Callable[[BaseMessage], None] | None = None,
) -> None:
    """Build the initial asset from the spec, appending each tool call as it finishes."""
    messages: list[BaseMessage] = [
        SystemMessage(prompts.BUILDER.format(max_tool_calls=max_tool_calls)),
        HumanMessage(f"Prompt: {prompt}\n\nSpec:\n{spec.model_dump_json(indent=2)}"),
    ]
    await _run_loop(model, tools, messages, max_tool_calls, calls, on_response)


async def patch(
    model: BaseChatModel,
    tools: list[StructuredTool],
    issues: list[Issue],
    scene_graph: dict[str, Any],
    max_tool_calls: int,
    calls: list[dict[str, Any]],
    on_response: Callable[[BaseMessage], None] | None = None,
    reverted: bool = False,
) -> None:
    """Patch the existing scene using only the critic's issues and the current scene graph."""
    issues_json = json.dumps([item.model_dump() for item in issues], indent=2)
    scene_json = json.dumps(scene_graph, indent=2)
    notice = (
        "Your previous fix lowered the score and was reverted to the best version. "
        "Try a different fix instead of repeating it.\n\n"
        if reverted
        else ""
    )
    messages: list[BaseMessage] = [
        SystemMessage(prompts.BUILDER_PATCH.format(max_tool_calls=max_tool_calls)),
        HumanMessage(f"{notice}Issues to fix:\n{issues_json}\n\nCurrent scene graph:\n{scene_json}"),
    ]
    await _run_loop(model, tools, messages, max_tool_calls, calls, on_response)


async def _run_loop(
    model: BaseChatModel,
    tools: list[StructuredTool],
    messages: list[BaseMessage],
    max_tool_calls: int,
    calls: list[dict[str, Any]],
    on_response: Callable[[BaseMessage], None] | None = None,
) -> None:
    """Run the builder until it stops calling tools or reaches max_tool_calls.

    Each tool call is appended to `calls` as it completes, so the caller keeps
    the record even if the Blender server fails partway.
    """
    by_name = {t.name: t for t in tools}
    bound = model.bind_tools(tools)
    while len(calls) < max_tool_calls:
        reply = await bound.ainvoke(messages)
        if on_response is not None:
            on_response(reply)
        messages.append(reply)
        if not reply.tool_calls:
            return
        for call in reply.tool_calls:
            if len(calls) >= max_tool_calls:
                return
            result = await _run(by_name, call)
            calls.append({"tool": call["name"], "args": call["args"], "result": result})
            messages.append(ToolMessage(json.dumps(result), tool_call_id=call["id"]))


async def _run(tools: dict[str, StructuredTool], call: ToolCall) -> dict[str, Any]:
    tool = tools.get(call["name"])
    if tool is None:
        return {"error": f"unknown tool {call['name']!r}", "hint": f"use one of: {', '.join(tools)}"}
    return await tool.ainvoke(call["args"])
