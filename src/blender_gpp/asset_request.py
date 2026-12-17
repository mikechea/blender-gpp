"""The asset-request entry point: a prompt in, an asset and a run out.

The CLI, and later the asset-request MCP tool, are thin layers over
request_asset. Models and the Blender connection are inputs so tests can pass
scripted fakes and the in-process server.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel

from blender_gpp.blender import BlenderFailure, BlenderServer, connect, describe, root_exception
from blender_gpp.build_loop import BuildState, StopReason, build_graph, initial_state
from blender_gpp.run_folder import RunFolder


@dataclass(frozen=True)
class Settings:
    run_root: Path = Path("runs")
    max_tool_calls: int = 60


@dataclass(frozen=True)
class RoleModels:
    planner: BaseChatModel
    builder: BaseChatModel


@dataclass(frozen=True)
class RunResult:
    run_folder: Path
    stop_reason: StopReason
    asset_path: Path | None
    tool_calls: int
    tool_errors: int
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_folder": str(self.run_folder),
            "stop_reason": self.stop_reason,
            "asset_path": str(self.asset_path) if self.asset_path else None,
            "tool_calls": self.tool_calls,
            "tool_errors": self.tool_errors,
            "error": self.error,
        }


async def request_asset(
    prompt: str, settings: Settings, models: RoleModels, blender: BlenderServer
) -> RunResult:
    folder = RunFolder.create(settings.run_root, prompt)
    state = initial_state(prompt)
    unexpected: BaseException | None = None
    try:
        async with connect(blender, folder.server_log) as session:
            graph = build_graph(models.planner, models.builder, session, folder, settings.max_tool_calls)
            state = BuildState(**await graph.ainvoke(state))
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
        error=state.get("error"),
    )
    folder.write_json(folder.summary, {"prompt": prompt, **result.to_dict()})
    if unexpected is not None:
        raise unexpected
    return result
