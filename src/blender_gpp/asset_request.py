"""The asset-request entry point: a prompt in, an asset and a run out.

The CLI, and later the asset-request MCP tool, are thin layers over
request_asset. Models and the Blender connection are inputs so tests can pass
scripted fakes and the in-process server.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel

from blender_gpp.blender import BlenderFailure, BlenderServer, connect, describe, root_exception
from blender_gpp.build_loop import BuildState, StopReason, build_graph, initial_state
from blender_gpp.run_folder import RunFolder
from blender_gpp.spend import PriceTable, SpendTracker, default_price_table


@dataclass(frozen=True)
class Settings:
    run_root: Path = Path("runs")
    max_tool_calls: int = 60
    max_iterations: int = 6
    max_spend: float = 0.50
    threshold: float = 8.0
    plateau_patience: int = 2
    price_table: PriceTable = field(default_factory=default_price_table)

    def __post_init__(self) -> None:
        if self.max_iterations < 1:
            raise ValueError(f"max_iterations must be at least 1, got {self.max_iterations}")
        if self.plateau_patience < 1:
            raise ValueError(f"plateau_patience must be at least 1, got {self.plateau_patience}")
        if self.max_spend <= 0:
            raise ValueError(f"max_spend must be positive, got {self.max_spend}")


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_folder": str(self.run_folder),
            "stop_reason": self.stop_reason,
            "asset_path": str(self.asset_path) if self.asset_path else None,
            "scores": list(self.scores),
            "best_iteration": self.best_iteration,
            "best_score": self.best_score,
            "spend": self.spend,
            "tool_calls": self.tool_calls,
            "tool_errors": self.tool_errors,
            "error": self.error,
        }


async def request_asset(
    prompt: str, settings: Settings, models: RoleModels, blender: BlenderServer
) -> RunResult:
    folder = RunFolder.create(settings.run_root, prompt)
    state = initial_state(prompt)
    tracker = SpendTracker(settings.price_table)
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
                tracker,
            )
            # Up to 5 nodes per iteration (builder, capture, critic, router, restore), plus setup/export.
            state = BuildState(**await graph.ainvoke(state, config={"recursion_limit": settings.max_iterations * 5 + 10}))
    except BlenderFailure as exc:
        state["stop_reason"], state["error"] = "failed", str(exc)
    except Exception as exc:
        unexpected = root_exception(exc)
        state["stop_reason"], state["error"] = "failed", describe(exc)
    result = RunResult(
        run_folder=folder.path,
        stop_reason=state.get("stop_reason", "failed"),
        asset_path=state.get("asset_path"),
        tool_calls=state["tool_calls"],
        tool_errors=state["tool_errors"],
        scores=tuple(state["scores"]),
        best_iteration=state.get("best_iteration"),
        best_score=state.get("best_score"),
        spend=tracker.total,
        error=state.get("error"),
    )
    folder.write_json(folder.summary, {"prompt": prompt, **result.to_dict()})
    if unexpected is not None:
        raise unexpected
    return result
