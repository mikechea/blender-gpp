"""The build loop graph: prepare scene, planner, builder, capture, critic, router, restore, export.

Every node is async so tool calls stay on the event loop that owns the Blender
connection. A failure node sets stop_reason="failed" (routing to export if a
best version exists, otherwise ending); the planner and router check the spend
budget before each iteration (stopping with spend_budget if reached); the router
sets stop_reason to converged, plateau, iteration_budget, or spend_budget and
routes to export, or routes through restore on a score drop.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph

from blender_gpp.blender import Blender, BlenderFailure
from blender_gpp.builder import BUILDER_TOOLS, build, is_tool_error, patch
from blender_gpp.critic import CriticFailed, Critique, critique
from blender_gpp.planner import PlannerFailed, plan
from blender_gpp.run_folder import RunFolder
from blender_gpp.spec import Spec
from blender_gpp.spend import ModelPrice, lookup_price, message_cost, model_name

StopReason = Literal["converged", "plateau", "iteration_budget", "spend_budget", "failed"]


class BuildState(TypedDict):
    prompt: str
    iteration: int
    tool_calls: int
    tool_errors: int
    spend: float
    scores: list[float]
    reverted: bool
    spec: NotRequired[Spec]
    scene_graph: NotRequired[dict[str, Any]]
    last_critique: NotRequired[Critique]
    best_score: NotRequired[float]
    best_iteration: NotRequired[int]
    best_critique: NotRequired[Critique]
    asset_path: NotRequired[Path]
    stop_reason: NotRequired[StopReason]
    error: NotRequired[str]


Update = dict[str, Any]


def initial_state(prompt: str) -> BuildState:
    return {
        "prompt": prompt,
        "iteration": 0,
        "tool_calls": 0,
        "tool_errors": 0,
        "spend": 0.0,
        "scores": [],
        "reverted": False,
    }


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
    prices: Mapping[str, ModelPrice],
):
    planner_price = lookup_price(model_name(planner_model), prices)
    builder_price = lookup_price(model_name(builder_model), prices)
    critic_price = lookup_price(model_name(critic_model), prices)

    def meter(state: BuildState, price: ModelPrice | None) -> tuple[Callable[[AIMessage], None], Callable[[], float]]:
        total = state["spend"]

        def record(message: AIMessage) -> None:
            nonlocal total
            total += message_cost(message, price)

        return record, lambda: total
    async def load_best(best_iteration: int, label: str) -> tuple[dict[str, Any] | None, str | None]:
        try:
            loaded = await blender.call("load_blend", {"path": str(folder.scene(best_iteration))})
        except BlenderFailure as exc:
            return None, str(exc)
        if is_tool_error(loaded):
            return None, f"{label} failed (load_blend): {loaded['error']} ({loaded.get('hint', '')})"
        return loaded, None

    async def prepare_scene(state: BuildState) -> Update:
        try:
            await blender.call("reset_scene")
        except BlenderFailure as exc:
            return _failed(str(exc))
        return {}

    async def planner(state: BuildState) -> Update:
        record, spend = meter(state, planner_price)
        try:
            spec = await plan(planner_model, state["prompt"], on_response=record)
        except PlannerFailed as exc:
            return _failed(f"planner returned no valid spec: {exc}") | {"spend": spend()}
        folder.write_json(folder.spec, spec.model_dump())
        total = spend()
        update: Update = {"spec": spec, "spend": total}
        if total >= max_spend:
            update["stop_reason"] = "spend_budget"
        return update

    async def builder(state: BuildState) -> Update:
        iteration = state["iteration"] + 1
        calls: list[dict[str, Any]] = []
        record, spend = meter(state, builder_price)
        update: Update = {"iteration": iteration}
        try:
            tools = await blender.tools(BUILDER_TOOLS)
            if iteration == 1:
                await build(builder_model, tools, state["prompt"], _spec(state), max_tool_calls, calls, on_response=record)
            else:
                reverted = state["reverted"]
                target = _best_critique(state) if reverted else _critique(state)
                await patch(
                    builder_model,
                    tools,
                    target.issues,
                    _scene_graph(state),
                    max_tool_calls,
                    calls,
                    reverted=reverted,
                    on_response=record,
                )
        except BlenderFailure as exc:
            update |= _failed(str(exc))
        finally:
            folder.write_json(folder.tool_calls(iteration), calls)
        errors = sum(is_tool_error(c["result"]) for c in calls)
        return update | {
            "tool_calls": state["tool_calls"] + len(calls),
            "tool_errors": state["tool_errors"] + errors,
            "spend": spend(),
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
        record, spend = meter(state, critic_price)
        try:
            result = await critique(
                critic_model,
                _spec(state),
                _scene_graph(state),
                folder.contact_sheet(iteration),
                on_response=record,
            )
        except CriticFailed as exc:
            return _failed(f"critic returned no valid critique: {exc}") | {"spend": spend()}
        folder.write_json(folder.critique(iteration), result.model_dump())
        return {"last_critique": result, "scores": [*state["scores"], result.score], "spend": spend()}

    async def router(state: BuildState) -> Update:
        iteration = state["iteration"]
        score = state["scores"][-1]
        prev_best = state.get("best_score")
        update: Update = {"reverted": False}
        if prev_best is None or score > prev_best:
            best_iteration = iteration
            update |= {"best_score": score, "best_iteration": iteration, "best_critique": _critique(state)}
        else:
            best_iteration = _best_iteration(state)
            if score < prev_best:
                update["reverted"] = True
        if score >= threshold:
            return update | {"stop_reason": "converged"}
        if iteration - best_iteration >= plateau_patience:
            return update | {"stop_reason": "plateau"}
        if iteration >= max_iterations:
            return update | {"stop_reason": "iteration_budget"}
        if state["spend"] >= max_spend:
            return update | {"stop_reason": "spend_budget"}
        return update

    async def restore(state: BuildState) -> Update:
        loaded, err = await load_best(_best_iteration(state), "restore")
        if err is not None or loaded is None:
            return _failed(err or "restore failed")
        return {"scene_graph": loaded}

    async def export_glb(path: Path) -> str | None:
        try:
            result = await blender.call("export_glb", {"path": str(path)})
        except BlenderFailure as exc:
            return str(exc)
        if is_tool_error(result):
            return f"export failed: {result['error']} ({result.get('hint', '')})"
        return None

    async def export(state: BuildState) -> Update:
        already_failed = state.get("stop_reason") == "failed"
        best_iteration = state.get("best_iteration")
        first_pass_error: str | None = None
        if state["scores"] and folder.scene(1).is_file() and folder.contact_sheet(1).is_file():
            _, first_pass_error = await load_best(1, "first pass")
            if first_pass_error is None:
                first_pass_error = await export_glb(folder.first_glb)
            if first_pass_error is None:
                shutil.copyfile(folder.contact_sheet(1), folder.first_views)
        if best_iteration is not None:
            _, err = await load_best(best_iteration, "export")
            if err is not None:
                return {} if already_failed else _failed(err)
        err = await export_glb(folder.final_glb)
        if err is not None:
            return {} if already_failed else _failed(err)
        shutil.copyfile(folder.final_glb, folder.asset)
        if best_iteration is not None and folder.contact_sheet(best_iteration).is_file():
            shutil.copyfile(folder.contact_sheet(best_iteration), folder.final_views)
        if first_pass_error and not already_failed:
            return {"asset_path": folder.asset} | _failed(first_pass_error)
        return {"asset_path": folder.asset}

    def unless_stopped(next_node: str):
        return lambda state: END if "stop_reason" in state else next_node

    def unless_stopped_or_export(next_node: str):
        def route(state: BuildState) -> str:
            if "stop_reason" not in state:
                return next_node
            return "export" if "best_iteration" in state else END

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
    graph.add_conditional_edges("builder", unless_stopped_or_export("capture"), ["capture", "export", END])
    graph.add_conditional_edges("capture", unless_stopped_or_export("critic"), ["critic", "export", END])
    graph.add_conditional_edges("critic", unless_stopped_or_export("router"), ["router", "export", END])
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


def _best_iteration(state: BuildState) -> int:
    if "best_iteration" not in state:
        raise RuntimeError("node ran before a best version was recorded")
    return state["best_iteration"]


def _best_critique(state: BuildState) -> Critique:
    if "best_critique" not in state:
        raise RuntimeError("node ran before a best critique was recorded")
    return state["best_critique"]
