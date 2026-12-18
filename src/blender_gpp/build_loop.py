"""The build loop graph: prepare scene, planner, builder, capture, critic, router, restore, export.

Every node is async so tool calls stay on the event loop that owns the Blender
connection. A failure sets stop_reason="failed"; the router sets stop_reason for
converged, plateau, iteration_budget, or spend_budget, or sends a dropped score
through restore to reload the best version. Export loads the best version before
writing the asset whenever one exists.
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
    reverted: bool
    best_score: NotRequired[float]
    best_iteration: NotRequired[int]
    best_critique: NotRequired[Critique]
    spec: NotRequired[Spec]
    scene_graph: NotRequired[dict[str, Any]]
    last_critique: NotRequired[Critique]
    asset_path: NotRequired[Path]
    stop_reason: NotRequired[StopReason]
    error: NotRequired[str]


Update = dict[str, Any]


def initial_state(prompt: str) -> BuildState:
    return {"prompt": prompt, "iteration": 0, "tool_calls": 0, "tool_errors": 0, "spend": 0.0, "scores": [], "reverted": False}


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
    plateau_patience: int,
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
                target = _best_critique(state) if state["reverted"] else _critique(state)
                await patch(
                    builder_model,
                    tools,
                    target.issues,
                    _scene_graph(state),
                    max_tool_calls,
                    calls,
                    record,
                    reverted=state["reverted"],
                )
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
        iteration = state["iteration"]
        best_score = state.get("best_score")
        dropped = best_score is not None and score < best_score
        update: Update = {"reverted": False}
        if best_score is None or score > best_score:
            best_iteration = iteration
            update["best_score"] = score
            update["best_iteration"] = best_iteration
            update["best_critique"] = _critique(state)
        else:
            best_iteration = _best_iteration(state)
        if score >= threshold:
            return update | {"stop_reason": "converged"}
        if iteration - best_iteration >= plateau_patience:
            return update | {"stop_reason": "plateau"}
        if iteration >= max_iterations:
            return update | {"stop_reason": "iteration_budget"}
        if state["spend"] >= max_spend:
            return update | {"stop_reason": "spend_budget"}
        return update | {"reverted": dropped}

    async def load_best(iteration: int, label: str) -> tuple[dict[str, Any] | None, str | None]:
        loaded = await blender.call("load_blend", {"path": str(folder.scene(iteration))})
        if is_tool_error(loaded):
            return None, f"{label}: {loaded['error']} ({loaded.get('hint', '')})"
        return loaded, None

    async def restore(state: BuildState) -> Update:
        try:
            loaded, error = await load_best(_best_iteration(state), "restore failed")
        except BlenderFailure as exc:
            return _failed(str(exc))
        if error is not None:
            return _failed(error)
        return {"scene_graph": loaded}

    async def export(state: BuildState) -> Update:
        already_failed = state.get("stop_reason") == "failed"

        def on_error(message: str) -> Update:
            return {} if already_failed else _failed(message)

        try:
            best = state.get("best_iteration")
            if best is not None:
                _, error = await load_best(best, "export failed (load_blend)")
                if error is not None:
                    return on_error(error)
            result = await blender.call("export_glb", {"path": str(folder.asset)})
        except BlenderFailure as exc:
            return on_error(str(exc))
        if is_tool_error(result):
            return on_error(f"export failed: {result['error']} ({result.get('hint', '')})")
        return {"asset_path": folder.asset}

    def unless_stopped(next_node: str, *, export_on_best: bool = False):
        def route(state: BuildState) -> str:
            if "stop_reason" not in state:
                return next_node
            if export_on_best and "best_iteration" in state:
                return "export"
            return END

        return route

    def after_router(state: BuildState) -> str:
        if "stop_reason" in state:
            return "export"
        return "restore" if state["reverted"] else "builder"

    graph = StateGraph(BuildState)
    graph.add_node("prepare_scene", prepare_scene)
    graph.add_node("planner", planner)
    graph.add_node("builder", builder)
    graph.add_node("capture", capture)
    graph.add_node("critic", critic)
    graph.add_node("router", router)
    graph.add_node("restore", restore)
    graph.add_node("export", export)
    graph.add_edge(START, "prepare_scene")
    graph.add_conditional_edges("prepare_scene", unless_stopped("planner"), ["planner", END])
    graph.add_conditional_edges("planner", unless_stopped("builder"), ["builder", END])
    graph.add_conditional_edges("builder", unless_stopped("capture", export_on_best=True), ["capture", "export", END])
    graph.add_conditional_edges("capture", unless_stopped("critic", export_on_best=True), ["critic", "export", END])
    graph.add_conditional_edges("critic", unless_stopped("router", export_on_best=True), ["router", "export", END])
    graph.add_conditional_edges("router", after_router, ["builder", "restore", "export"])
    graph.add_conditional_edges("restore", unless_stopped("builder"), ["builder", END])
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
        raise RuntimeError("node ran before the critic produced a critique")
    return state["last_critique"]


def _best_critique(state: BuildState) -> Critique:
    if "best_critique" not in state:
        raise RuntimeError("node ran before a best critique was recorded")
    return state["best_critique"]


def _best_iteration(state: BuildState) -> int:
    if "best_iteration" not in state:
        raise RuntimeError("node ran before a best iteration was recorded")
    return state["best_iteration"]
