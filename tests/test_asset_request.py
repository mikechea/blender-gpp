import asyncio
import json
import sys
from pathlib import Path

import pytest
from fakes import ScriptedChatModel, part, spec_message, tool_calls
from langchain_core.messages import AIMessage, ToolMessage
from mcp import StdioServerParameters

from blender_gpp import scene
from blender_gpp.asset_request import RoleModels, Settings, request_asset
from blender_gpp.blender import BlenderServer
from blender_gpp.server import mcp

BUILDER_TOOLS = {"add_primitive", "transform", "duplicate", "delete", "set_material", "add_modifier", "list_scene"}

TABLE = [
    part("tabletop", size=(1.2, 0.8, 0.05), color="#8b5a2b", relation="on top of the legs"),
    part("leg", kind="cylinder", size=(0.06, 0.06, 0.7), color="#5d3a1a", relation="under the tabletop"),
]

BUILD_TABLE = [
    tool_calls(
        ("add_primitive", {"kind": "cylinder", "name": "leg", "size": [0.06, 0.06, 0.7]}),
        ("add_primitive", {"kind": "cube", "name": "tabletop", "size": [1.2, 0.8, 0.05], "location": [0, 0, 0.7]}),
    ),
    tool_calls(("set_material", {"name": "tabletop", "color": "#8b5a2b"})),
    AIMessage(content="Built the table."),
]


def request(
    tmp_path: Path,
    planner_script: list[AIMessage],
    builder_script: list[AIMessage],
    blender: BlenderServer = mcp,
    **settings,
):
    planner = ScriptedChatModel(script=planner_script)
    builder = ScriptedChatModel(script=builder_script)
    result = asyncio.run(
        request_asset(
            "a small wooden table",
            Settings(run_root=tmp_path, **settings),
            RoleModels(planner=planner, builder=builder),
            blender,
        )
    )
    return result, planner, builder


def test_single_iteration_builds_and_exports_the_asset(tmp_path):
    result, _, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE)

    assert result.stop_reason == "iteration_budget"
    assert result.tool_errors == 0
    assert result.asset_path is not None and result.asset_path.read_bytes()[:4] == b"glTF"
    assert result.asset_path.parent == result.run_folder
    assert sorted(p["name"] for p in scene.list_scene()["parts"]) == ["leg", "tabletop"]


def test_run_folder_records_spec_tool_calls_asset_and_summary(tmp_path):
    result, _, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE)

    folder = result.run_folder
    assert folder.parent == tmp_path and folder.name.endswith("-a-small-wooden-table")
    assert json.loads((folder / "spec.json").read_text()) == {"parts": TABLE}
    calls = json.loads((folder / "iteration-1" / "tool_calls.json").read_text())
    assert [c["tool"] for c in calls] == ["add_primitive", "add_primitive", "set_material"]
    assert calls[1]["args"]["name"] == "tabletop"
    assert calls[1]["result"]["bounds_max"] == [0.6, 0.4, 0.75]
    assert (folder / "asset.glb").is_file()
    assert json.loads((folder / "summary.json").read_text()) == {
        "prompt": "a small wooden table",
        "run_folder": str(folder),
        "stop_reason": "iteration_budget",
        "asset_path": str(folder / "asset.glb"),
        "tool_calls": 3,
        "tool_errors": 0,
        "error": None,
    }
    assert (result.tool_calls, result.tool_errors) == (3, 0)


def test_builder_is_offered_only_the_modeling_tools(tmp_path):
    _, _, builder = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE)

    assert builder.calls and all(call["tools"] == BUILDER_TOOLS for call in builder.calls)


def test_builder_cannot_call_tools_outside_the_allow_list(tmp_path):
    script = [*BUILD_TABLE[:2], tool_calls(("reset_scene", {}), ("export_glb", {"path": str(tmp_path / "x.glb")})), BUILD_TABLE[2]]

    result, _, _ = request(tmp_path, [spec_message(TABLE)], script)

    assert result.tool_errors == 2
    assert result.stop_reason == "iteration_budget"
    assert scene.list_scene()["count"] == 2
    assert not (tmp_path / "x.glb").exists()


def test_tool_errors_are_counted_returned_to_the_builder_and_not_fatal(tmp_path):
    script = [
        tool_calls(
            ("transform", {"name": "ghost", "location": [0, 0, 1]}),
            ("add_primitive", {"kind": "blob", "name": "leg", "size": [0.06, 0.06, 0.7]}),
        ),
        *BUILD_TABLE,
    ]

    result, _, builder = request(tmp_path, [spec_message(TABLE)], script)

    assert result.tool_errors == 2
    assert result.stop_reason == "iteration_budget"
    assert result.asset_path is not None and result.asset_path.is_file()
    returned = [m for m in builder.calls[1]["messages"] if isinstance(m, ToolMessage)]
    assert [("error" in json.loads(m.content)) for m in returned] == [True, True]
    assert "ghost" in returned[0].content
    assert json.loads((result.run_folder / "summary.json").read_text())["tool_errors"] == 2


def test_builder_stops_at_the_tool_call_cap(tmp_path):
    def add(name):
        return ("add_primitive", {"kind": "cube", "name": name, "size": [1, 1, 1]})

    script = [tool_calls(add("a"), add("b")), tool_calls(add("c"), add("d")), tool_calls(add("e"))]

    result, _, builder = request(tmp_path, [spec_message(TABLE)], script, max_tool_calls=3)

    assert result.tool_calls == 3
    assert len(builder.calls) == 2
    assert [p["name"] for p in scene.list_scene()["parts"]] == ["a", "b", "c"]
    assert result.stop_reason == "iteration_budget"


DUPLICATE_NAMES = spec_message([part("leg"), part("leg")])
UNKNOWN_KIND = spec_message([part("blob", kind="blob")])


def test_invalid_spec_is_retried_once_with_the_reason(tmp_path):
    result, planner, _ = request(tmp_path, [DUPLICATE_NAMES, spec_message(TABLE)], BUILD_TABLE)

    assert result.stop_reason == "iteration_budget"
    assert len(planner.calls) == 2
    assert any("leg" in str(m.content) for m in planner.calls[1]["messages"][2:])
    assert json.loads((result.run_folder / "spec.json").read_text()) == {"parts": TABLE}


def test_second_invalid_spec_fails_the_run_before_building(tmp_path):
    result, planner, builder = request(tmp_path, [DUPLICATE_NAMES, UNKNOWN_KIND], BUILD_TABLE)

    assert result.stop_reason == "failed"
    assert result.asset_path is None
    assert result.error and "blob" in result.error
    assert len(planner.calls) == 2 and not builder.calls
    assert not (result.run_folder / "spec.json").exists()
    summary = json.loads((result.run_folder / "summary.json").read_text())
    assert (summary["stop_reason"], summary["asset_path"]) == ("failed", None)


def test_blender_server_failure_mid_run_fails_and_keeps_the_record(tmp_path):
    crashing = StdioServerParameters(command=sys.executable, args=[str(Path(__file__).parent / "crashing_server.py")])

    result, _, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, blender=crashing)

    assert result.stop_reason == "failed"
    assert result.asset_path is None and result.error
    folder = result.run_folder
    assert json.loads((folder / "spec.json").read_text()) == {"parts": TABLE}
    calls = json.loads((folder / "iteration-1" / "tool_calls.json").read_text())
    assert [c["args"]["name"] for c in calls] == ["leg"]
    assert json.loads((folder / "summary.json").read_text())["stop_reason"] == "failed"
    assert not (folder / "asset.glb").exists()
    assert "add_primitive" in (folder / "server.log").read_text()


def test_model_error_is_raised_after_recording_a_failed_run(tmp_path):
    builder_script = [tool_calls(("add_primitive", {"kind": "cube", "name": "leg", "size": [1, 1, 1]}))]

    with pytest.raises(AssertionError, match="script exhausted"):
        request(tmp_path, [spec_message(TABLE)], builder_script)

    [folder] = tmp_path.iterdir()
    summary = json.loads((folder / "summary.json").read_text())
    assert summary["stop_reason"] == "failed" and "script exhausted" in summary["error"]
    assert [c["tool"] for c in json.loads((folder / "iteration-1" / "tool_calls.json").read_text())] == ["add_primitive"]


def test_blender_server_that_never_starts_fails_the_run(tmp_path):
    dead = StdioServerParameters(command=sys.executable, args=["-c", "import sys; sys.exit(3)"])

    result, planner, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, blender=dead)

    assert result.stop_reason == "failed" and result.error
    assert not planner.calls
    assert json.loads((result.run_folder / "summary.json").read_text())["stop_reason"] == "failed"
