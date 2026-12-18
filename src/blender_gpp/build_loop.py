"""The build loop graph: prepare scene, planner, builder, capture, critic, router, export.

Every node is async so tool calls stay on the event loop that owns the Blender
connection. A failure node sets stop_reason="failed" and ends the run; the
router sets stop_reason to converge or stop at the iteration budget and routes
to export.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph

from blender_gpp.blender import Blender, BlenderFailure
from blender_gpp.builder import BUILDER_TOOLS, build, is_tool_error, patch
from blender_gpp.critic import CriticFailed, Critique, critique
from blender_gpp.planner import PlannerFailed, plan
from blender_gpp.run_folder import RunFolder
from blender_gpp.spec import Spec
from blender_gpp.spend import SpendTracker

StopReason = Literal["converged", "plateau", "iteration_budget", "spend_budget", "failed"]


class BuildState(TypedDict):
    prompt: str
    iteration: int
    tool_calls: int
    tool_errors: int
    spend: float
    scores: list[float]
    spec: NotRequired[Spec]
    scene_graph: NotRequired[dict[str, Any]]
    last_critique: NotRequired[Critique]
    asset_path: NotRequired[Path]
    stop_reason: NotRequired[StopReason]
    error: NotRequired[str]


Update = dict[str, Any]


def initial_state(prompt: str) -> BuildState:
    return {"prompt": prompt, "iteration": 0, "tool_calls": 0, "tool_errors": 0, "spend": 0.0, "scores": []}


def build_graph(
    planner_model: BaseChatModel,
    builder_model: BaseChatModel,
    critic_model: BaseChatModel,
    blender: Blender,
    folder: RunFolder,
    max_tool_calls: int,
    max_iterations: int,
    max_spend: float,
    threshold: float,
    tracker: SpendTracker,
):
    async def prepare_scene(state: BuildState) -> Update:
        try:
            await blender.call("reset_scene")
        except BlenderFailure as exc:
            return _failed(str(exc))
        return {}

    async def planner(state: BuildState) -> Update:
        try:
            spec = await plan(planner_model, state["prompt"], tracker.recorder(planner_model))
        except PlannerFailed as exc:
            return _failed(f"planner returned no valid spec: {exc}") | {"spend": tracker.total}
        folder.write_json(folder.spec, spec.model_dump())
        update: Update = {"spec": spec, "spend": tracker.total}
        if tracker.total >= max_spend:
            update["stop_reason"] = "spend_budget"
        return update

    async def builder(state: BuildState) -> Update:
        iteration = state["iteration"] + 1
        calls: list[dict[str, Any]] = []
        update: Update = {"iteration": iteration}
        record = tracker.recorder(builder_model)
        try:
            tools = await blender.tools(BUILDER_TOOLS)
            if iteration == 1:
                await build(builder_model, tools, state["prompt"], _spec(state), max_tool_calls, calls, record)
            else:
                last = _critique(state)
                await patch(builder_model, tools, last.issues, _scene_graph(state), max_tool_calls, calls, record)
        except BlenderFailure as exc:
            update |= _failed(str(exc))
        finally:
            folder.write_json(folder.tool_calls(iteration), calls)
        errors = sum(is_tool_error(c["result"]) for c in calls)
        return update | {
            "tool_calls": state["tool_calls"] + len(calls),
            "tool_errors": state["tool_errors"] + errors,
            "spend": tracker.total,
        }

    async def capture(state: BuildState) -> Update:
        iteration = state["iteration"]
        try:
            scene_graph: dict[str, Any] = {}
            for step, run in (
                ("save_blend", lambda: blender.call("save_blend", {"path": str(folder.scene(iteration))})),
                ("render_views", lambda: blender.render_views(folder.contact_sheet(iteration))),
                ("list_scene", lambda: blender.call("list_scene")),
            ):
                result = await run()
                if is_tool_error(result):
                    return _failed(f"capture failed ({step}): {result['error']} ({result.get('hint', '')})")
                scene_graph = result
        except BlenderFailure as exc:
            return _failed(str(exc))
        folder.write_json(folder.scene_graph(iteration), scene_graph)
        return {"scene_graph": scene_graph}

    async def critic(state: BuildState) -> Update:
        iteration = state["iteration"]
        try:
            result = await critique(
                critic_model, _spec(state), _scene_graph(state), folder.contact_sheet(iteration), tracker.recorder(critic_model)
            )
        except CriticFailed as exc:
            return _failed(f"critic returned no valid critique: {exc}") | {"spend": tracker.total}
        folder.write_json(folder.critique(iteration), result.model_dump())
        return {"last_critique": result, "scores": [*state["scores"], result.score], "spend": tracker.total}

    async def router(state: BuildState) -> Update:
        score = state["scores"][-1]
        if score >= threshold:
            return {"stop_reason": "converged"}
        if state["iteration"] >= max_iterations:
            return {"stop_reason": "iteration_budget"}
        if state["spend"] >= max_spend:
            return {"stop_reason": "spend_budget"}
        return {}

    async def export(state: BuildState) -> Update:
        try:
            result = await blender.call("export_glb", {"path": str(folder.asset)})
        except BlenderFailure as exc:
            return _failed(str(exc))
        if is_tool_error(result):
            return _failed(f"export failed: {result['error']} ({result['hint']})")
        return {"asset_path": folder.asset}

    def unless_stopped(next_node: str):
        return lambda state: END if "stop_reason" in state else next_node

    def after_router(state: BuildState) -> str:
        return "export" if "stop_reason" in state else "builder"

    graph = StateGraph(BuildState)
    graph.add_node("prepare_scene", prepare_scene)
    graph.add_node("planner", planner)
    graph.add_node("builder", builder)
    graph.add_node("capture", capture)
    graph.add_node("critic", critic)
    graph.add_node("router", router)
    graph.add_node("export", export)
    graph.add_edge(START, "prepare_scene")
    graph.add_conditional_edges("prepare_scene", unless_stopped("planner"), ["planner", END])
    graph.add_conditional_edges("planner", unless_stopped("builder"), ["builder", END])
    graph.add_conditional_edges("builder", unless_stopped("capture"), ["capture", END])
    graph.add_conditional_edges("capture", unless_stopped("critic"), ["critic", END])
    graph.add_conditional_edges("critic", unless_stopped("router"), ["router", END])
    graph.add_conditional_edges("router", after_router, ["builder", "export"])
    graph.add_edge("export", END)
    return graph.compile()


def _failed(error: str) -> Update:
    return {"stop_reason": "failed", "error": error}


def _spec(state: BuildState) -> Spec:
    if "spec" not in state:
        raise RuntimeError("node ran before the planner produced a spec")
    return state["spec"]


def _scene_graph(state: BuildState) -> dict[str, Any]:
    if "scene_graph" not in state:
        raise RuntimeError("node ran before capture recorded a scene graph")
    return state["scene_graph"]


def _critique(state: BuildState) -> Critique:
    if "last_critique" not in state:
        raise RuntimeError("builder patch ran before the critic produced a critique")
    return state["last_critique"]
