#!/usr/bin/env python3
"""Check that request_asset exports the earliest best-scoring scene.

The checker drives the real build loop with scripted models and the in-process
Blender server. It enumerates every score sequence in a small bound.
"""

from __future__ import annotations

import asyncio
import json
import struct
import sys
import tempfile
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field

from blender_gpp.asset_request import RoleModels, Settings, request_asset
from blender_gpp.server import mcp

SCORES = (5.0, 7.0, 9.0)
MAX_ITERATIONS = 3
THRESHOLD = 8.0
PLATEAU_PATIENCE = 2
SYNC_COMMIT = "a484d56c724cd3eba83e035a4e226534f600e161"


class ScriptedChatModel(BaseChatModel):
    script: list[AIMessage]
    model_name: str = "scripted"
    calls: list[dict] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        return self.bind(tools=[convert_to_openai_tool(t) for t in tools], **kwargs)

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.calls.append({"messages": list(messages)})
        if len(self.calls) > len(self.script):
            raise AssertionError(f"script exhausted after {len(self.script)} responses")
        return ChatResult(generations=[ChatGeneration(message=self.script[len(self.calls) - 1])])


def tool_call(name: str, args: dict) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "call_0"}])


def spec_message() -> AIMessage:
    spec = {
        "parts": [
            {
                "name": "mark1",
                "kind": "cube",
                "size": [0.4, 0.4, 0.4],
                "color": "#888888",
                "relation": "on the ground",
            }
        ]
    }
    return tool_call("Spec", spec)


def critique_message(score: float) -> AIMessage:
    rubric = {"parts_present": score, "proportions": score, "silhouette": score, "colors": score}
    return tool_call("Critique", {"rubric": rubric, "score": score, "issues": []})


def expected_trace(scores: tuple[float, ...]) -> tuple[list[float], int | None, str | None]:
    """Replay the router in build_loop.router for one score prefix at a time."""
    seen: list[float] = []
    best_score: float | None = None
    best_iteration: int | None = None
    for iteration, score in enumerate(scores, start=1):
        seen.append(score)
        if best_score is None or score > best_score:
            best_score = score
            best_iteration = iteration
        if score >= THRESHOLD:
            return seen, best_iteration, "converged"
        if iteration - best_iteration >= PLATEAU_PATIENCE:
            return seen, best_iteration, "plateau"
        if iteration >= MAX_ITERATIONS:
            return seen, best_iteration, "iteration_budget"
    return seen, best_iteration, None


def glb_node_names(path: Path) -> set[str]:
    data = path.read_bytes()
    if data[:4] != b"glTF":
        raise AssertionError(f"{path} is not a glb")
    chunk_len = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(data[20 : 20 + chunk_len].decode("utf-8"))
    return {node["name"] for node in gltf.get("nodes", []) if "name" in node}


def builder_script() -> list[AIMessage]:
    script: list[AIMessage] = []
    for iteration in range(1, MAX_ITERATIONS + 1):
        script.append(
            tool_call(
                "add_primitive",
                {"kind": "cube", "name": f"mark{iteration}", "size": [0.3, 0.3, 0.3]},
            )
        )
        script.append(AIMessage(content=f"Added mark{iteration}."))
    return script


def run_sequence(scores: tuple[float, ...], run_root: Path) -> None:
    seen, best_iteration, stop_reason = expected_trace(scores)
    if stop_reason is None or best_iteration is None:
        raise AssertionError(f"score sequence {scores} does not stop inside the bound")
    planner = ScriptedChatModel(script=[spec_message()])
    builder = ScriptedChatModel(script=builder_script())
    critic = ScriptedChatModel(script=[critique_message(score) for score in scores])
    result = asyncio.run(
        request_asset(
            "marked cube",
            Settings(
                run_root=run_root,
                max_iterations=MAX_ITERATIONS,
                threshold=THRESHOLD,
                plateau_patience=PLATEAU_PATIENCE,
                max_spend=100.0,
            ),
            RoleModels(planner=planner, builder=builder, critic=critic),
            mcp,
        )
    )
    if result.stop_reason != stop_reason or list(result.scores) != seen or result.best_iteration != best_iteration:
        raise AssertionError(
            "router mismatch for scores "
            f"{scores}: got stop={result.stop_reason} scores={result.scores} "
            f"best={result.best_iteration}, expected stop={stop_reason} scores={tuple(seen)} best={best_iteration}"
        )
    if result.asset_path is None or not result.asset_path.is_file():
        raise AssertionError(f"scores {scores}: no exported asset")
    scene = json.loads((result.run_folder / f"iteration-{best_iteration}" / "scene.json").read_text())
    expected_names = {part["name"] for part in scene["parts"]}
    exported = glb_node_names(result.asset_path)
    if exported != expected_names:
        raise AssertionError(
            f"scores {scores}: exported {sorted(exported)} but best iteration {best_iteration} "
            f"saved {sorted(expected_names)}"
        )


def sequences() -> list[tuple[float, ...]]:
    found: list[tuple[float, ...]] = []

    def walk(prefix: tuple[float, ...]) -> None:
        for score in SCORES:
            scores = prefix + (score,)
            _, _, stop_reason = expected_trace(scores)
            if stop_reason is None:
                walk(scores)
            else:
                found.append(scores)

    walk(())
    return found


def main() -> int:
    cases = sequences()
    print(f"checking {len(cases)} score sequences; sync commit {SYNC_COMMIT}")
    with tempfile.TemporaryDirectory(prefix="best-export-") as tmp:
        root = Path(tmp)
        for index, scores in enumerate(cases, start=1):
            run_sequence(scores, root / f"case-{index}")
            print(f"ok {index}/{len(cases)} {scores}")
    print("passed")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print(f"failed: {exc}", file=sys.stderr)
        sys.exit(1)
