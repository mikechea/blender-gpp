"""The build loop graph: prepare scene, planner, builder, export.

Every node is async so tool calls stay on the event loop that owns the Blender
connection. A node that sets stop_reason ends the run.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph

from blender_gpp.blender import Blender, BlenderFailure
from blender_gpp.builder import BUILDER_TOOLS, build, is_tool_error
from blender_gpp.planner import PlannerFailed, plan
from blender_gpp.run_folder import RunFolder
from blender_gpp.spec import Spec

StopReason = Literal["converged", "plateau", "iteration_budget", "spend_budget", "failed"]


class BuildState(TypedDict):
    prompt: str
    iteration: int
    tool_calls: int
    tool_errors: int
    spec: NotRequired[Spec]
    asset_path: NotRequired[Path]
    stop_reason: NotRequired[StopReason]
    error: NotRequired[str]


Update = dict[str, Any]


def initial_state(prompt: str) -> BuildState:
    return {"prompt": prompt, "iteration": 0, "tool_calls": 0, "tool_errors": 0}


def build_graph(
    planner_model: BaseChatModel,
    builder_model: BaseChatModel,
    blender: Blender,
    folder: RunFolder,
    max_tool_calls: int,
):
    async def prepare_scene(state: BuildState) -> Update:
        try:
            await blender.call("reset_scene")
        except BlenderFailure as exc:
            return {"stop_reason": "failed", "error": str(exc)}
        return {}

    async def planner(state: BuildState) -> Update:
        try:
            spec = await plan(planner_model, state["prompt"])
        except PlannerFailed as exc:
            return {"stop_reason": "failed", "error": f"planner returned an invalid spec twice: {exc}"}
        folder.write_json(folder.spec, spec.model_dump())
        return {"spec": spec}

    async def builder(state: BuildState) -> Update:
        iteration = state["iteration"] + 1
        calls: list[dict[str, Any]] = []
        update: Update = {"iteration": iteration}
        try:
            tools = await blender.tools(BUILDER_TOOLS)
            await build(builder_model, tools, state["prompt"], _spec(state), max_tool_calls, calls)
        except BlenderFailure as exc:
            update |= {"stop_reason": "failed", "error": str(exc)}
        finally:
            folder.write_json(folder.tool_calls(iteration), calls)
        errors = sum(is_tool_error(c["result"]) for c in calls)
        return update | {
            "tool_calls": state["tool_calls"] + len(calls),
            "tool_errors": state["tool_errors"] + errors,
        }

    async def export(state: BuildState) -> Update:
        try:
            result = await blender.call("export_glb", {"path": str(folder.asset)})
        except BlenderFailure as exc:
            return {"stop_reason": "failed", "error": str(exc)}
        if is_tool_error(result):
            return {"stop_reason": "failed", "error": f"export failed: {result['error']} ({result['hint']})"}
        # Without a critic there is one iteration per asset request, so the budget is always spent.
        return {"asset_path": folder.asset, "stop_reason": "iteration_budget"}

    def unless_stopped(next_node: str):
        return lambda state: END if "stop_reason" in state else next_node

    graph = StateGraph(BuildState)
    graph.add_node("prepare_scene", prepare_scene)
    graph.add_node("planner", planner)
    graph.add_node("builder", builder)
    graph.add_node("export", export)
    graph.add_edge(START, "prepare_scene")
    graph.add_conditional_edges("prepare_scene", unless_stopped("planner"), ["planner", END])
    graph.add_conditional_edges("planner", unless_stopped("builder"), ["builder", END])
    graph.add_conditional_edges("builder", unless_stopped("export"), ["export", END])
    graph.add_edge("export", END)
    return graph.compile()


def _spec(state: BuildState) -> Spec:
    if "spec" not in state:
        raise RuntimeError("the builder ran before the planner produced a spec")
    return state["spec"]
