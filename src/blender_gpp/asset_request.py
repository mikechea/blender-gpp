"""The asset-request entry point: a prompt in, an asset and a run out.

The CLI, and later the asset-request MCP tool, are thin layers over
request_asset. Models and the Blender connection are inputs so tests can pass
scripted fakes and the in-process server.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel

from blender_gpp.blender import BlenderFailure, BlenderServer, connect, describe, root_exception
from blender_gpp.build_loop import BuildState, StopReason, build_graph, initial_state
from blender_gpp.run_folder import RunFolder
from blender_gpp.spend import DEFAULT_PRICES, ModelPrice


@dataclass(frozen=True)
class Settings:
    run_root: Path = Path("runs")
    max_tool_calls: int = 60
    max_iterations: int = 6
    max_spend: float = 0.50
    threshold: float = 8.0
    plateau_patience: int = 2
    prices: Mapping[str, ModelPrice] = field(default_factory=lambda: dict(DEFAULT_PRICES))

    def __post_init__(self) -> None:
        if self.max_iterations < 1:
            raise ValueError(f"max_iterations must be at least 1, got {self.max_iterations}")
        if self.max_spend < 0:
            raise ValueError(f"max_spend must be non-negative, got {self.max_spend}")
        if self.plateau_patience < 1:
            raise ValueError(f"plateau_patience must be at least 1, got {self.plateau_patience}")


@dataclass(frozen=True)
class RoleModels:
    planner: BaseChatModel
    builder: BaseChatModel
    critic: BaseChatModel


@dataclass(frozen=True)
class RunResult:
    run_folder: Path
    stop_reason: StopReason
    asset_path: Path | None
    tool_calls: int
    tool_errors: int
    scores: tuple[float, ...] = ()
    best_iteration: int | None = None
    best_score: float | None = None
    spend: float = 0.0
    error: str | None = None
    first_glb: Path | None = None
    final_glb: Path | None = None
    first_views: Path | None = None
    final_views: Path | None = None
    first_score: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_folder": str(self.run_folder),
            "stop_reason": self.stop_reason,
            "asset_path": str(self.asset_path) if self.asset_path else None,
            "scores": list(self.scores),
            "best_iteration": self.best_iteration,
            "best_score": self.best_score,
            "tool_calls": self.tool_calls,
            "tool_errors": self.tool_errors,
            "spend": self.spend,
            "error": self.error,
            "first_glb": str(self.first_glb) if self.first_glb else None,
            "final_glb": str(self.final_glb) if self.final_glb else None,
            "first_views": str(self.first_views) if self.first_views else None,
            "final_views": str(self.final_views) if self.final_views else None,
            "first_score": self.first_score,
        }


async def request_asset(
    prompt: str, settings: Settings, models: RoleModels, blender: BlenderServer
) -> RunResult:
    folder = RunFolder.create(settings.run_root, prompt)
    state = initial_state(prompt)
    unexpected: BaseException | None = None
    try:
        async with connect(blender, folder.server_log) as session:
            graph = build_graph(
                models.planner,
                models.builder,
                models.critic,
                session,
                folder,
                settings.max_tool_calls,
                settings.max_iterations,
                settings.max_spend,
                settings.threshold,
                settings.plateau_patience,
                settings.prices,
            )
            # Up to 5 nodes per iteration (builder, capture, critic, router, restore), plus setup/export.
            state = BuildState(**await graph.ainvoke(state, config={"recursion_limit": settings.max_iterations * 5 + 10}))
    except BlenderFailure as exc:
        state["stop_reason"], state["error"] = "failed", str(exc)
    except Exception as exc:
        unexpected = root_exception(exc)
        state["stop_reason"], state["error"] = "failed", describe(exc)
    scores = tuple(state["scores"])
    result = RunResult(
        run_folder=folder.path,
        stop_reason=state.get("stop_reason", "failed"),
        asset_path=state.get("asset_path"),
        tool_calls=state["tool_calls"],
        tool_errors=state["tool_errors"],
        scores=scores,
        best_iteration=state.get("best_iteration"),
        best_score=state.get("best_score"),
        spend=state["spend"],
        error=state.get("error"),
        first_glb=folder.first_glb if folder.first_glb.is_file() else None,
        final_glb=folder.final_glb if folder.final_glb.is_file() else None,
        first_views=folder.first_views if folder.first_views.is_file() else None,
        final_views=folder.final_views if folder.final_views.is_file() else None,
        first_score=scores[0] if scores else None,
    )
    folder.write_json(folder.summary, {"prompt": prompt, **result.to_dict()})
    if unexpected is not None:
        raise unexpected
    return result
