import asyncio
import json
import struct
import sys
from pathlib import Path

import pytest
from fakes import ScriptedChatModel, critique_message, issue, part, spec_message, tool_calls, with_usage
from langchain_core.messages import AIMessage, ToolMessage
from mcp import StdioServerParameters

from blender_gpp import scene
from blender_gpp.asset_request import RoleModels, Settings, request_asset
from blender_gpp.blender import BlenderServer
from blender_gpp.server import mcp
from blender_gpp.spend import ModelPrice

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
    critic_script: list[AIMessage] | None = None,
    blender: BlenderServer = mcp,
    **settings,
):
    planner = ScriptedChatModel(script=planner_script)
    builder = ScriptedChatModel(script=builder_script)
    critic = ScriptedChatModel(script=[critique_message(8.0)] if critic_script is None else critic_script)
    result = asyncio.run(
        request_asset(
            "a small wooden table",
            Settings(run_root=tmp_path, **settings),
            RoleModels(planner=planner, builder=builder, critic=critic),
            blender,
        )
    )
    return result, planner, builder, critic


def test_converges_on_first_iteration_and_records_capture_artifacts(tmp_path):
    result, _, _, critic = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, [critique_message(8.0)])

    assert result.stop_reason == "converged"
    assert result.scores == (8.0,)
    assert result.asset_path is not None and result.asset_path.read_bytes()[:4] == b"glTF"
    it1 = result.run_folder / "iteration-1"
    assert (it1 / "scene.blend").is_file()
    assert scene.load_blend(str(it1 / "scene.blend"))["count"] == 2
    assert (it1 / "contact_sheet.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    captured_scene = json.loads((it1 / "scene.json").read_text())
    assert sorted(p["name"] for p in captured_scene["parts"]) == ["leg", "tabletop"]
    captured_critique = json.loads((it1 / "critique.json").read_text())
    assert captured_critique["score"] == 8.0
    assert (it1 / "tool_calls.json").is_file()
    summary = json.loads((result.run_folder / "summary.json").read_text())
    assert summary["scores"] == [8.0]
    assert summary["stop_reason"] == "converged"
    content = critic.calls[0]["messages"][-1].content
    assert isinstance(content, list)
    assert any(isinstance(b, dict) and b.get("type") == "image" for b in content)
    text = " ".join(b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text")
    assert "on top of the legs" in text and "bounds_max" in text
    assert "a small wooden table" not in text


def test_converges_after_patching_and_records_each_iteration(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("transform", {"name": "tabletop", "location": [0, 0, 0.72]})),
        AIMessage(content="Raised tabletop."),
    ]
    critic_script = [
        critique_message(5.0, [issue("tabletop", "too low", "move z to 0.72")]),
        critique_message(9.0),
    ]

    result, planner, _, critic = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "converged"
    assert result.scores == (5.0, 9.0)
    assert result.tool_calls == 4
    assert len(planner.calls) == 1
    assert len(critic.calls) == 2
    for n in (1, 2):
        it = result.run_folder / f"iteration-{n}"
        for name in ("scene.blend", "contact_sheet.png", "scene.json", "critique.json", "tool_calls.json"):
            assert (it / name).is_file()
    summary = json.loads((result.run_folder / "summary.json").read_text())
    assert summary["scores"] == [5.0, 9.0]
    by_name = {p["name"]: p for p in scene.list_scene()["parts"]}
    assert by_name["tabletop"]["location"] == [0.0, 0.0, 0.72]
    assert "leg" in by_name


def test_stops_at_default_iteration_cap_when_score_stays_below_threshold(tmp_path):
    builder_script = [*BUILD_TABLE, *(AIMessage(content="Patched.") for _ in range(5))]
    critic_script = [critique_message(float(s)) for s in (3, 4, 5, 6, 7, 7.5)]

    result, _, _, critic = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "iteration_budget"
    assert result.scores == (3.0, 4.0, 5.0, 6.0, 7.0, 7.5)
    assert result.asset_path is not None and result.asset_path.read_bytes()[:4] == b"glTF"
    assert len(critic.calls) == 6
    assert (result.run_folder / "iteration-6" / "critique.json").is_file()
    assert not (result.run_folder / "iteration-7").exists()


def test_custom_threshold_and_max_iterations(tmp_path):
    builder_script = [*BUILD_TABLE, AIMessage(content="Patched.")]
    critic_script = [critique_message(8.5), critique_message(9.0)]

    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script, threshold=9.0, max_iterations=4)

    assert result.stop_reason == "converged"
    assert result.scores == (8.5, 9.0)


def test_stops_at_custom_iteration_cap(tmp_path):
    builder_script = [*BUILD_TABLE, AIMessage(content="Patched.")]
    critic_script = [critique_message(5.0), critique_message(6.0)]

    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script, max_iterations=2)

    assert result.stop_reason == "iteration_budget"
    assert result.scores == (5.0, 6.0)
    assert not (result.run_folder / "iteration-3").exists()


def test_non_positive_max_iterations_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="max_iterations"):
        request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, max_iterations=0)


def test_issues_beyond_three_are_dropped_before_reaching_builder(tmp_path):
    five = [issue(f"part_{i}", f"problem_{i}", f"fix_{i}") for i in range(1, 6)]
    builder_script = [*BUILD_TABLE, AIMessage(content="Patched.")]
    critic_script = [critique_message(5.0, five), critique_message(8.0)]

    result, _, builder, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "converged"
    saved = json.loads((result.run_folder / "iteration-1" / "critique.json").read_text())
    assert [i["part"] for i in saved["issues"]] == ["part_1", "part_2", "part_3"]
    patch_prompt = str(builder.calls[len(BUILD_TABLE)]["messages"][-1].content)
    for kept in ("part_1", "part_2", "part_3"):
        assert kept in patch_prompt
    for dropped in ("part_4", "part_5"):
        assert dropped not in patch_prompt


def test_builder_receives_only_issues_and_scene_graph_on_later_iterations(tmp_path):
    builder_script = [*BUILD_TABLE, AIMessage(content="Patched.")]
    critic_script = [
        critique_message(5.0, [issue("tabletop", "too high", "lower it")]),
        critique_message(8.0),
    ]

    _, _, builder, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    patch_messages = builder.calls[len(BUILD_TABLE)]["messages"]
    assert not any(isinstance(m, ToolMessage) for m in patch_messages)
    text = str(patch_messages[-1].content)
    assert "tabletop" in text and "too high" in text and "lower it" in text
    assert "bounds_max" in text
    assert "on top of the legs" not in text
    assert "under the tabletop" not in text
    assert "a small wooden table" not in text
    assert not any(isinstance(m.content, list) for m in patch_messages)


def test_reverts_to_best_version_on_score_drop_and_tells_builder(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        tool_calls(
            ("transform", {"name": "tabletop", "location": [0, 0, 5.0]}),
            ("add_primitive", {"kind": "cube", "name": "bad_part", "size": [1, 1, 1]}),
        ),
        AIMessage(content="Bad fix."),
        AIMessage(content="Left reverted scene intact."),
        AIMessage(content="Done."),
    ]
    critic_script = [
        critique_message(6.0, [issue("tabletop", "too low", "raise it")]),
        critique_message(3.0, [issue("tabletop", "too high", "lower it")]),
        critique_message(7.0, [issue("tabletop", "slightly off", "nudge it")]),
        critique_message(8.5),
    ]

    result, _, builder, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "converged"
    assert (result.best_iteration, result.best_score) == (4, 8.5)
    iter2_prompt = str(builder.calls[len(BUILD_TABLE)]["messages"][-1].content)
    iter3_prompt = str(builder.calls[len(BUILD_TABLE) + 2]["messages"][-1].content)
    iter4_prompt = str(builder.calls[len(BUILD_TABLE) + 3]["messages"][-1].content)
    assert "revert" not in iter2_prompt.lower()
    assert "revert" in iter3_prompt.lower()
    assert "bad_part" not in iter3_prompt
    assert "too low" in iter3_prompt and "raise it" in iter3_prompt
    assert "too high" not in iter3_prompt and "lower it" not in iter3_prompt
    assert "revert" not in iter4_prompt.lower()
    it3_scene = json.loads((result.run_folder / "iteration-3" / "scene.json").read_text())
    by_name = {p["name"]: p for p in it3_scene["parts"]}
    assert sorted(by_name) == ["leg", "tabletop"]
    assert by_name["tabletop"]["location"] == [0.0, 0.0, 0.7]


def test_tie_score_does_not_revert_or_replace_best_iteration(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("transform", {"name": "tabletop", "location": [0, 0, 0.72]})),
        AIMessage(content="Nudged tabletop."),
        AIMessage(content="Done."),
    ]
    critic_script = [
        critique_message(6.0, [issue("tabletop", "too low", "raise it")]),
        critique_message(6.0, [issue("tabletop", "still off", "try again")]),
        critique_message(8.0),
    ]

    result, _, builder, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "converged"
    iter3_prompt = str(builder.calls[len(BUILD_TABLE) + 2]["messages"][-1].content)
    assert "revert" not in iter3_prompt.lower()
    it3_scene = json.loads((result.run_folder / "iteration-3" / "scene.json").read_text())
    by_name = {p["name"]: p for p in it3_scene["parts"]}
    assert by_name["tabletop"]["location"] == [0.0, 0.0, 0.72]


def test_stops_on_plateau_after_two_iterations_without_a_new_best(tmp_path):
    builder_script = [*BUILD_TABLE, *(AIMessage(content="Patched.") for _ in range(3))]
    critic_script = [critique_message(s) for s in (5.0, 6.0, 4.0, 6.0)]

    result, _, _, critic = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "plateau"
    assert result.scores == (5.0, 6.0, 4.0, 6.0)
    assert (result.best_iteration, result.best_score) == (2, 6.0)
    assert len(critic.calls) == 4
    assert not (result.run_folder / "iteration-5").exists()
    summary = json.loads((result.run_folder / "summary.json").read_text())
    assert (summary["stop_reason"], summary["best_iteration"], summary["best_score"]) == ("plateau", 2, 6.0)


def test_plateau_counter_resets_on_new_best(tmp_path):
    builder_script = [*BUILD_TABLE, *(AIMessage(content="Patched.") for _ in range(4))]
    critic_script = [critique_message(s) for s in (5.0, 5.0, 6.0, 5.0, 8.0)]

    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "converged"
    assert (result.best_iteration, result.best_score) == (5, 8.0)


def test_non_positive_plateau_patience_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="plateau_patience"):
        request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, plateau_patience=0)


def _glb_node_names(path: Path) -> set[str]:
    data = path.read_bytes()
    assert data[:4] == b"glTF"
    length, chunk_type = struct.unpack_from("<I4s", data, 12)
    assert chunk_type == b"JSON"
    payload = json.loads(data[20 : 20 + length].decode("utf-8"))
    return {node["name"] for node in payload.get("nodes", [])}


def test_exports_best_version_when_stopped_on_plateau(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("add_primitive", {"kind": "cube", "name": "good_part", "size": [0.2, 0.2, 0.2]})),
        AIMessage(content="Added good part."),
        tool_calls(("add_primitive", {"kind": "cube", "name": "bad_part_1", "size": [0.2, 0.2, 0.2]})),
        AIMessage(content="Added bad part 1."),
        tool_calls(("add_primitive", {"kind": "cube", "name": "bad_part_2", "size": [0.2, 0.2, 0.2]})),
        AIMessage(content="Added bad part 2."),
    ]
    critic_script = [critique_message(s) for s in (5.0, 7.0, 4.0, 6.0)]

    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "plateau"
    assert (result.best_iteration, result.best_score) == (2, 7.0)
    assert result.asset_path is not None
    assert _glb_node_names(result.asset_path) == {"leg", "tabletop", "good_part"}
    assert {p["name"] for p in scene.list_scene()["parts"]} == {"leg", "tabletop", "good_part"}


def test_exports_best_version_when_stopped_on_iteration_budget(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("add_primitive", {"kind": "cube", "name": "bad_part", "size": [0.2, 0.2, 0.2]})),
        AIMessage(content="Added bad part."),
    ]
    critic_script = [critique_message(7.0), critique_message(4.0)]

    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script, max_iterations=2)

    assert result.stop_reason == "iteration_budget"
    assert (result.best_iteration, result.best_score) == (1, 7.0)
    assert result.asset_path is not None
    assert _glb_node_names(result.asset_path) == {"leg", "tabletop"}


def test_exports_best_version_when_later_iteration_fails(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("add_primitive", {"kind": "cube", "name": "bad_part", "size": [0.2, 0.2, 0.2]})),
        AIMessage(content="Added bad part."),
    ]
    critic_script = [critique_message(6.0), AIMessage(content="Not a critique")]

    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "failed"
    assert result.error and "critic" in result.error
    assert (result.best_iteration, result.best_score) == (1, 6.0)
    assert result.asset_path is not None
    assert _glb_node_names(result.asset_path) == {"leg", "tabletop"}


def test_empty_scene_fails_cleanly_at_capture(tmp_path):
    result, _, _, critic = request(tmp_path, [spec_message(TABLE)], [AIMessage(content="Done.")])

    assert result.stop_reason == "failed"
    assert result.asset_path is None
    assert result.scores == ()
    assert result.error and "empty" in result.error
    assert not critic.calls
    assert json.loads((result.run_folder / "summary.json").read_text())["stop_reason"] == "failed"


def test_invalid_critique_fails_the_run_and_keeps_capture_artifacts(tmp_path):
    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, [AIMessage(content="Looks great!")])

    assert result.stop_reason == "failed"
    assert result.asset_path is None
    assert result.scores == ()
    assert result.best_iteration is None and result.best_score is None
    it1 = result.run_folder / "iteration-1"
    assert (it1 / "scene.blend").is_file()
    assert (it1 / "contact_sheet.png").is_file()
    assert (it1 / "scene.json").is_file()
    assert not (it1 / "critique.json").exists()


def test_single_iteration_builds_and_exports_the_asset(tmp_path):
    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE)

    assert result.stop_reason == "converged"
    assert result.tool_errors == 0
    assert result.asset_path is not None and result.asset_path.read_bytes()[:4] == b"glTF"
    assert result.asset_path.parent == result.run_folder
    assert sorted(p["name"] for p in scene.list_scene()["parts"]) == ["leg", "tabletop"]


def test_run_folder_records_spec_tool_calls_asset_and_summary(tmp_path):
    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE)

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
        "stop_reason": "converged",
        "asset_path": str(folder / "asset.glb"),
        "scores": [8.0],
        "best_iteration": 1,
        "best_score": 8.0,
        "spend": 0.0,
        "tool_calls": 3,
        "tool_errors": 0,
        "error": None,
    }
    assert (result.best_iteration, result.best_score) == (1, 8.0)
    assert (result.tool_calls, result.tool_errors) == (3, 0)


def test_builder_is_offered_only_the_modeling_tools(tmp_path):
    _, _, builder, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE)

    assert builder.calls and all(call["tools"] == BUILDER_TOOLS for call in builder.calls)


def test_builder_cannot_call_tools_outside_the_allow_list(tmp_path):
    script = [*BUILD_TABLE[:2], tool_calls(("reset_scene", {}), ("export_glb", {"path": str(tmp_path / "x.glb")})), BUILD_TABLE[2]]

    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], script)

    assert result.tool_errors == 2
    assert result.stop_reason == "converged"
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

    result, _, builder, _ = request(tmp_path, [spec_message(TABLE)], script)

    assert result.tool_errors == 2
    assert result.stop_reason == "converged"
    assert result.asset_path is not None and result.asset_path.is_file()
    returned = [m for m in builder.calls[1]["messages"] if isinstance(m, ToolMessage)]
    assert [("error" in json.loads(m.content)) for m in returned] == [True, True]
    assert "ghost" in returned[0].content
    assert json.loads((result.run_folder / "summary.json").read_text())["tool_errors"] == 2


def test_builder_stops_at_the_tool_call_cap(tmp_path):
    def add(name):
        return ("add_primitive", {"kind": "cube", "name": name, "size": [1, 1, 1]})

    script = [tool_calls(add("a"), add("b")), tool_calls(add("c"), add("d")), tool_calls(add("e"))]

    result, _, builder, _ = request(tmp_path, [spec_message(TABLE)], script, max_tool_calls=3)

    assert result.tool_calls == 3
    assert len(builder.calls) == 2
    assert [p["name"] for p in scene.list_scene()["parts"]] == ["a", "b", "c"]
    assert result.stop_reason == "converged"


DUPLICATE_NAMES = spec_message([part("leg"), part("leg")])
UNKNOWN_KIND = spec_message([part("blob", kind="blob")])


def test_invalid_spec_is_retried_once_with_the_reason(tmp_path):
    result, planner, _, _ = request(tmp_path, [DUPLICATE_NAMES, spec_message(TABLE)], BUILD_TABLE)

    assert result.stop_reason == "converged"
    assert len(planner.calls) == 2
    assert any("leg" in str(m.content) for m in planner.calls[1]["messages"][2:])
    assert json.loads((result.run_folder / "spec.json").read_text()) == {"parts": TABLE}


def test_second_invalid_spec_fails_the_run_before_building(tmp_path):
    result, planner, builder, critic = request(tmp_path, [DUPLICATE_NAMES, UNKNOWN_KIND], BUILD_TABLE)

    assert result.stop_reason == "failed"
    assert result.asset_path is None
    assert result.error and "blob" in result.error
    assert len(planner.calls) == 2 and not builder.calls and not critic.calls
    assert not (result.run_folder / "spec.json").exists()
    summary = json.loads((result.run_folder / "summary.json").read_text())
    assert (summary["stop_reason"], summary["asset_path"]) == ("failed", None)


def test_blender_server_failure_mid_run_fails_and_keeps_the_record(tmp_path):
    crashing = StdioServerParameters(command=sys.executable, args=[str(Path(__file__).parent / "crashing_server.py")])

    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, blender=crashing)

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

    result, planner, _, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, blender=dead)

    assert result.stop_reason == "failed" and result.error
    assert not planner.calls
    assert json.loads((result.run_folder / "summary.json").read_text())["stop_reason"] == "failed"


def test_spend_accumulates_across_roles_and_is_recorded_in_summary(tmp_path):
    # $10/M input, $20/M output:
    # planner: 1000 in ($0.01) + 500 out ($0.01) = $0.02
    # builder: (2000 + 1000 + 500) in ($0.035) + (100 + 100 + 50) out ($0.005) = $0.04
    # critic:  3000 in ($0.03) + 500 out ($0.01) = $0.04
    # total:   $0.10
    prices = {"scripted": ModelPrice(input_per_million=10.0, output_per_million=20.0)}
    planner_script = [with_usage(spec_message(TABLE), 1000, 500)]
    builder_script = [
        with_usage(BUILD_TABLE[0], 2000, 100),
        with_usage(BUILD_TABLE[1], 1000, 100),
        with_usage(BUILD_TABLE[2], 500, 50),
    ]
    critic_script = [with_usage(critique_message(8.0), 3000, 500)]

    result, _, _, _ = request(tmp_path, planner_script, builder_script, critic_script, price_table=prices)

    assert result.stop_reason == "converged"
    assert result.spend == pytest.approx(0.10)
    summary = json.loads((result.run_folder / "summary.json").read_text())
    assert summary["spend"] == pytest.approx(0.10)


def test_failed_planner_retry_spend_is_counted(tmp_path):
    # $10/M input, $0/M output: failed attempt 1000 in ($0.01) + valid attempt 2000 in ($0.02) = $0.03
    prices = {"scripted": ModelPrice(input_per_million=10.0, output_per_million=0.0)}
    planner_script = [with_usage(DUPLICATE_NAMES, 1000, 0), with_usage(spec_message(TABLE), 2000, 0)]

    result, _, _, _ = request(tmp_path, planner_script, BUILD_TABLE, price_table=prices)

    assert result.stop_reason == "converged"
    assert result.spend == pytest.approx(0.03)


def test_failed_run_still_reports_spend_from_completed_calls(tmp_path):
    prices = {"scripted": ModelPrice(input_per_million=10.0, output_per_million=0.0)}
    planner_script = [with_usage(DUPLICATE_NAMES, 1000, 0), with_usage(UNKNOWN_KIND, 2000, 0)]

    result, _, _, _ = request(tmp_path, planner_script, BUILD_TABLE, price_table=prices)

    assert result.stop_reason == "failed"
    assert result.spend == pytest.approx(0.03)
    assert json.loads((result.run_folder / "summary.json").read_text())["spend"] == pytest.approx(0.03)


def test_stops_at_spend_budget_before_next_iteration_and_exports_asset(tmp_path):
    # $10/M input: planner $0.01 + builder $0.02 + critic $0.02 = $0.05 == max_spend
    prices = {"scripted": ModelPrice(input_per_million=10.0, output_per_million=0.0)}
    planner_script = [with_usage(spec_message(TABLE), 1000, 0)]
    builder_script = [
        with_usage(BUILD_TABLE[0], 1000, 0),
        BUILD_TABLE[1],
        with_usage(BUILD_TABLE[2], 1000, 0),
        AIMessage(content="Should not run."),
    ]
    critic_script = [with_usage(critique_message(5.0), 2000, 0), critique_message(9.0)]

    result, _, builder, critic = request(
        tmp_path, planner_script, builder_script, critic_script, max_spend=0.05, price_table=prices
    )

    assert result.stop_reason == "spend_budget"
    assert result.spend == pytest.approx(0.05)
    assert result.scores == (5.0,)
    assert result.asset_path is not None and result.asset_path.read_bytes()[:4] == b"glTF"
    assert len(builder.calls) == 3
    assert len(critic.calls) == 1
    assert not (result.run_folder / "iteration-2").exists()


def test_stops_at_default_spend_budget_of_fifty_cents(tmp_path):
    # $100/M input: 5000 in = $0.50 == default max_spend
    prices = {"scripted": ModelPrice(input_per_million=100.0, output_per_million=0.0)}
    planner_script = [with_usage(spec_message(TABLE), 2000, 0)]
    critic_script = [with_usage(critique_message(5.0), 3000, 0), critique_message(9.0)]

    result, _, _, critic = request(tmp_path, planner_script, BUILD_TABLE, critic_script, price_table=prices)

    assert result.stop_reason == "spend_budget"
    assert result.spend == pytest.approx(0.50)
    assert result.asset_path is not None and result.asset_path.read_bytes()[:4] == b"glTF"
    assert len(critic.calls) == 1


def test_planner_reaching_spend_budget_stops_before_first_iteration(tmp_path):
    prices = {"scripted": ModelPrice(input_per_million=10.0, output_per_million=0.0)}
    planner_script = [with_usage(spec_message(TABLE), 5000, 0)]  # $0.05

    result, _, builder, critic = request(tmp_path, planner_script, BUILD_TABLE, max_spend=0.05, price_table=prices)

    assert result.stop_reason == "spend_budget"
    assert result.asset_path is None
    assert result.spend == pytest.approx(0.05)
    assert not builder.calls and not critic.calls
    assert (result.run_folder / "spec.json").is_file()


def test_convergence_wins_when_threshold_and_spend_budget_are_both_reached(tmp_path):
    prices = {"scripted": ModelPrice(input_per_million=10.0, output_per_million=0.0)}
    critic_script = [with_usage(critique_message(8.0), 5000, 0)]  # $0.05

    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, critic_script, max_spend=0.05, price_table=prices)

    assert result.stop_reason == "converged"
    assert result.spend == pytest.approx(0.05)


@pytest.mark.parametrize("bad_spend", [0, -0.5])
def test_non_positive_max_spend_is_rejected(tmp_path, bad_spend):
    with pytest.raises(ValueError, match="max_spend"):
        request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, max_spend=bad_spend)


def test_exports_best_version_when_stopped_on_spend_budget(tmp_path):
    # $10/M input: iter 1 costs $0.02 (score 7.0), iter 2 costs $0.03 (score 4.0) -> $0.05 == max_spend
    prices = {"scripted": ModelPrice(input_per_million=10.0, output_per_million=0.0)}
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("add_primitive", {"kind": "cube", "name": "bad_part", "size": [0.2, 0.2, 0.2]})),
        AIMessage(content="Added bad part."),
    ]
    critic_script = [
        with_usage(critique_message(7.0), 2000, 0),
        with_usage(critique_message(4.0), 3000, 0),
    ]

    result, _, _, _ = request(
        tmp_path, [spec_message(TABLE)], builder_script, critic_script, max_spend=0.05, price_table=prices
    )

    assert result.stop_reason == "spend_budget"
    assert (result.best_iteration, result.best_score) == (1, 7.0)
    assert result.asset_path is not None
    assert _glb_node_names(result.asset_path) == {"leg", "tabletop"}


def test_default_price_table_and_unknown_model_spend(tmp_path, caplog):
    # claude-sonnet-5-5 default: $3/M input, $15/M output -> 1000 in ($0.003) + 1000 out ($0.015) = $0.018
    # unknown model (builder, critic with default _llm_type "scripted") -> $0.0, warned once per model name
    planner = ScriptedChatModel(script=[with_usage(spec_message(TABLE), 1000, 1000)], model_name="claude-sonnet-5-5")
    builder = ScriptedChatModel(
        script=[with_usage(BUILD_TABLE[0], 5000, 5000), with_usage(BUILD_TABLE[1], 1000, 1000), BUILD_TABLE[2]]
    )
    critic = ScriptedChatModel(script=[with_usage(critique_message(8.0), 5000, 5000)], model_name="unknown:other-model")

    with caplog.at_level("WARNING", logger="blender_gpp.spend"):
        result = asyncio.run(
            request_asset(
                "a small wooden table",
                Settings(run_root=tmp_path),
                RoleModels(planner=planner, builder=builder, critic=critic),
                mcp,
            )
        )

    assert result.stop_reason == "converged"
    assert result.spend == pytest.approx(0.018)
    warnings = [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]
    assert sum("scripted" in msg for msg in warnings) == 1
    assert sum("unknown:other-model" in msg for msg in warnings) == 1
    assert not any("claude-sonnet-5-5" in msg for msg in warnings)


def test_prefixed_price_table_key_matches_bare_model_name(tmp_path):
    prices = {"anthropic:claude-sonnet-5-5": ModelPrice(input_per_million=3.0, output_per_million=15.0)}
    planner = ScriptedChatModel(script=[with_usage(spec_message(TABLE), 1000, 1000)], model_name="claude-sonnet-5-5")
    builder = ScriptedChatModel(script=BUILD_TABLE)
    critic = ScriptedChatModel(script=[critique_message(8.0)])

    result = asyncio.run(
        request_asset(
            "a small wooden table",
            Settings(run_root=tmp_path, price_table=prices),
            RoleModels(planner=planner, builder=builder, critic=critic),
            mcp,
        )
    )

    assert result.stop_reason == "converged"
    assert result.spend == pytest.approx(0.018)


def test_cli_accepts_max_spend_and_prints_spend(tmp_path, monkeypatch, capsys):
    from blender_gpp import cli

    captured: dict[str, Settings] = {}

    async def fake_request(prompt, settings, models, blender):
        captured["settings"] = settings
        return await request_asset(
            prompt,
            settings,
            RoleModels(
                planner=ScriptedChatModel(script=[with_usage(spec_message(TABLE), 1000, 1000)], model_name="claude-sonnet-5-5"),
                builder=ScriptedChatModel(script=BUILD_TABLE),
                critic=ScriptedChatModel(script=[critique_message(8.0)]),
            ),
            mcp,
        )

    monkeypatch.setattr(cli, "load_role_models", lambda *_: None)
    monkeypatch.setattr(cli, "request_asset", fake_request)

    exit_code = cli.main(["a small wooden table", "--run-root", str(tmp_path), "--max-spend", "0.25"])

    assert exit_code == 0
    assert captured["settings"].max_spend == 0.25
    out = capsys.readouterr().out
    assert "spend:" in out and "$0.0180" in out


def test_cli_prints_best_and_last_score_when_they_differ(tmp_path, monkeypatch, capsys):
    from blender_gpp import cli

    async def fake_request(prompt, settings, models, blender):
        return await request_asset(
            prompt,
            settings,
            RoleModels(
                planner=ScriptedChatModel(script=[spec_message(TABLE)]),
                builder=ScriptedChatModel(script=[*BUILD_TABLE, AIMessage(content="Patched.")]),
                critic=ScriptedChatModel(script=[critique_message(7.0), critique_message(4.0)]),
            ),
            mcp,
        )

    monkeypatch.setattr(cli, "load_role_models", lambda *_: None)
    monkeypatch.setattr(cli, "request_asset", fake_request)

    exit_code = cli.main(["a small wooden table", "--run-root", str(tmp_path), "--max-iterations", "2"])

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "score:       7 (best, iter 1; last 4)" in out
