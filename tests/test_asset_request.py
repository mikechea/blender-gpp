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
from blender_gpp.spend import DEFAULT_PRICES, ModelPrice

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
    model_names: tuple[str, str, str] = ("scripted", "scripted", "scripted"),
    **settings,
):
    planner_name, builder_name, critic_name = model_names
    planner = ScriptedChatModel(script=planner_script, model_name=planner_name)
    builder = ScriptedChatModel(script=builder_script, model_name=builder_name)
    critic = ScriptedChatModel(script=[critique_message(8.0)] if critic_script is None else critic_script, model_name=critic_name)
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
    it1 = result.run_folder / "iteration-1"
    assert (it1 / "scene.blend").is_file()
    assert (it1 / "contact_sheet.png").is_file()
    assert (it1 / "scene.json").is_file()
    assert not (it1 / "critique.json").exists()


def glb_node_names(path: Path) -> set[str]:
    data = path.read_bytes()
    assert data[:4] == b"glTF"
    chunk_len = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(data[20 : 20 + chunk_len].decode("utf-8"))
    return {node["name"] for node in gltf.get("nodes", [])}


def test_reverts_on_score_drop_restores_best_scene_and_passes_best_issues(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        # Iteration 2: bad fix adds an unwanted part
        tool_calls(("add_primitive", {"kind": "cube", "name": "bad_blob", "size": [2, 2, 2]})),
        AIMessage(content="Added blob."),
        # Iteration 3: after revert, raises tabletop slightly
        tool_calls(("transform", {"name": "tabletop", "location": [0, 0, 0.72]})),
        AIMessage(content="Fixed tabletop."),
    ]
    critic_script = [
        critique_message(7.0, [issue("tabletop", "too low", "raise to 0.72")]),
        critique_message(4.0, [issue("bad_blob", "giant block", "delete it")]),
        critique_message(9.0),
    ]

    result, _, builder, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "converged"
    assert result.scores == (7.0, 4.0, 9.0)
    assert result.best_iteration == 3
    assert result.best_score == 9.0
    # Builder call index for start of iteration 3: BUILD_TABLE (3) + iter2 (2) = 5
    iter3_text = " ".join(str(m.content) for m in builder.calls[5]["messages"])
    assert "reverted" in iter3_text.lower()
    assert "bad_blob" not in iter3_text
    assert "too low" in iter3_text and "raise to 0.72" in iter3_text
    assert "giant block" not in iter3_text
    assert result.asset_path is not None
    assert glb_node_names(result.asset_path) == {"leg", "tabletop"}


def test_tie_does_not_revert_and_keeps_earlier_best_iteration(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("add_primitive", {"kind": "cube", "name": "extra_tie", "size": [0.2, 0.2, 0.2]})),
        AIMessage(content="Added extra."),
        AIMessage(content="Done."),
    ]
    critic_script = [
        critique_message(6.0, [issue("tabletop", "issue 1", "fix 1")]),
        critique_message(6.0, [issue("extra_tie", "issue 2", "fix 2")]),
        critique_message(9.0),
    ]

    result, _, builder, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "converged"
    assert result.scores == (6.0, 6.0, 9.0)
    iter3_text = " ".join(str(m.content) for m in builder.calls[5]["messages"])
    assert "reverted" not in iter3_text.lower()
    assert "extra_tie" in iter3_text
    assert result.asset_path is not None
    assert "extra_tie" in glb_node_names(result.asset_path)


def test_stops_on_plateau_and_exports_best_version(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("add_primitive", {"kind": "cube", "name": "bad_1", "size": [1, 1, 1]})),
        AIMessage(content="Try 1."),
        tool_calls(("add_primitive", {"kind": "cube", "name": "bad_2", "size": [1, 1, 1]})),
        AIMessage(content="Try 2."),
    ]
    critic_script = [
        critique_message(6.0, [issue("tabletop", "low", "raise")]),
        critique_message(5.0, [issue("bad_1", "bad", "remove")]),
        critique_message(6.0, [issue("bad_2", "still not better", "remove")]),
    ]

    result, _, _, critic = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "plateau"
    assert result.scores == (6.0, 5.0, 6.0)
    assert (result.best_iteration, result.best_score) == (1, 6.0)
    assert len(critic.calls) == 3
    summary = json.loads((result.run_folder / "summary.json").read_text())
    assert (summary["best_iteration"], summary["best_score"]) == (1, 6.0)
    assert result.asset_path is not None
    assert glb_node_names(result.asset_path) == {"leg", "tabletop"}


def test_plateau_resets_on_new_best_and_reverted_flag_clears(tmp_path):
    builder_script = [*BUILD_TABLE, *(AIMessage(content="Patch.") for _ in range(3))]
    critic_script = [
        critique_message(5.0),
        critique_message(4.0),  # 1 stale -> revert
        critique_message(7.0),  # new best -> resets plateau & clears reverted
        critique_message(8.5),  # converged
    ]

    result, _, builder, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    assert result.stop_reason == "converged"
    assert result.scores == (5.0, 4.0, 7.0, 8.5)
    assert (result.best_iteration, result.best_score) == (4, 8.5)
    iter4_text = " ".join(str(m.content) for m in builder.calls[len(BUILD_TABLE) + 2]["messages"])
    assert "reverted" not in iter4_text.lower()


def test_exports_best_version_on_iteration_budget_and_post_critique_failure(tmp_path):
    budget_root = tmp_path / "budget"
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("add_primitive", {"kind": "cube", "name": "worse", "size": [1, 1, 1]})),
        AIMessage(content="Worse."),
    ]
    res_budget, _, _, _ = request(
        budget_root,
        [spec_message(TABLE)],
        builder_script,
        [critique_message(7.0), critique_message(5.0)],
        max_iterations=2,
    )
    assert res_budget.stop_reason == "iteration_budget"
    assert (res_budget.best_iteration, res_budget.best_score) == (1, 7.0)
    assert res_budget.asset_path is not None and glb_node_names(res_budget.asset_path) == {"leg", "tabletop"}

    fail_root = tmp_path / "fail"
    res_fail, _, _, _ = request(
        fail_root,
        [spec_message(TABLE)],
        builder_script,
        [critique_message(7.0), AIMessage(content="not a critique")],
    )
    assert res_fail.stop_reason == "failed"
    assert (res_fail.best_iteration, res_fail.best_score) == (1, 7.0)
    assert res_fail.asset_path is not None and glb_node_names(res_fail.asset_path) == {"leg", "tabletop"}


def test_best_version_is_none_on_pre_critique_failure_and_patience_validated(tmp_path):
    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], [AIMessage(content="Empty.")])
    assert result.stop_reason == "failed"
    assert (result.best_iteration, result.best_score) == (None, None)

    with pytest.raises(ValueError, match="plateau_patience"):
        request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, plateau_patience=0)


def test_cli_prints_best_and_last_score_when_they_differ(tmp_path, monkeypatch, capsys):
    from blender_gpp import cli
    from blender_gpp.asset_request import RunResult

    fake_result = RunResult(
        run_folder=tmp_path / "run",
        stop_reason="plateau",
        asset_path=tmp_path / "run" / "asset.glb",
        tool_calls=5,
        tool_errors=0,
        scores=(7.0, 5.0, 5.0),
        best_iteration=1,
        best_score=7.0,
    )
    monkeypatch.setattr(cli, "load_dotenv", lambda: False)
    monkeypatch.setattr(cli, "load_role_models", lambda *a: None)

    async def fake_request(*a, **kw):
        return fake_result

    monkeypatch.setattr(cli, "request_asset", fake_request)
    assert cli.main(["a table"]) == 0
    assert "7 (best, iter 1; last 5)" in capsys.readouterr().out

    fake_result = RunResult(
        run_folder=tmp_path / "run",
        stop_reason="plateau",
        asset_path=tmp_path / "run" / "asset.glb",
        tool_calls=5,
        tool_errors=0,
        scores=(6.0, 5.0, 6.0),
        best_iteration=1,
        best_score=6.0,
    )
    assert cli.main(["a table"]) == 0
    assert "6 (best, iter 1; last 6)" in capsys.readouterr().out


def test_cli_accepts_max_spend_and_prints_total_spend(tmp_path, monkeypatch, capsys):
    from blender_gpp import cli
    from blender_gpp.asset_request import RunResult

    seen_settings: list[Settings] = []
    monkeypatch.setattr(cli, "load_dotenv", lambda: False)
    monkeypatch.setattr(cli, "load_role_models", lambda *a: None)

    async def fake_request(prompt, settings, models, server):
        seen_settings.append(settings)
        return RunResult(
            run_folder=tmp_path / "run",
            stop_reason="spend_budget",
            asset_path=tmp_path / "run" / "asset.glb",
            tool_calls=2,
            tool_errors=0,
            scores=(7.0,),
            best_iteration=1,
            best_score=7.0,
            spend=0.1234,
        )

    monkeypatch.setattr(cli, "request_asset", fake_request)
    assert cli.main(["a table", "--max-spend", "1.25"]) == 0
    assert seen_settings[0].max_spend == 1.25
    assert "spend:       $0.1234" in capsys.readouterr().out


def test_spend_accumulates_across_roles_and_reports_in_summary(tmp_path, monkeypatch):
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    prices = {
        "planner-m": ModelPrice(10.0, 20.0),
        "builder-m": ModelPrice(2.0, 4.0),
        "critic-m": ModelPrice(5.0, 15.0),
    }
    # Planner (2 calls: retry + valid): (1000+2000)*10 + (500+1000)*20 = 30k + 30k = 60k / 1M = 0.06
    planner_script = [
        with_usage(spec_message([part("leg"), part("leg")]), 1_000, 500),
        with_usage(spec_message(TABLE), 2_000, 1_000),
    ]
    # Builder (3 calls): (10_000+5_000+5_000)*2 + (2_500+0+2_500)*4 = 40k + 20k = 60k / 1M = 0.06
    builder_script = [
        with_usage(BUILD_TABLE[0], 10_000, 2_500),
        with_usage(BUILD_TABLE[1], 5_000, 0),
        with_usage(BUILD_TABLE[2], 5_000, 2_500),
    ]
    # Critic (1 call): 4_000*5 + 1_000*15 = 20k + 15k = 35k / 1M = 0.035
    critic_script = [with_usage(critique_message(8.0), 4_000, 1_000)]

    result, _, _, _ = request(
        tmp_path,
        planner_script,
        builder_script,
        critic_script,
        model_names=("planner-m", "builder-m", "critic-m"),
        prices=prices,
    )

    assert result.stop_reason == "converged"
    assert result.spend == pytest.approx(0.155)
    summary = json.loads((result.run_folder / "summary.json").read_text())
    assert summary["spend"] == pytest.approx(0.155)


def test_stops_at_spend_cap_before_next_iteration_and_exports_best_version(tmp_path):
    prices = {"scripted": ModelPrice(1.0, 0.0)}  # $1 per 1M input tokens
    # Iter 1: planner 0.10 + builder 0.10 + critic 0.05 = 0.25 (< 0.50 default cap)
    # Iter 2: builder 0.15 + critic 0.10 = 0.25 -> total 0.50 (== 0.50 default cap)
    builder_script = [
        with_usage(BUILD_TABLE[0], 100_000, 0),
        BUILD_TABLE[1],
        BUILD_TABLE[2],
        # Iteration 2 adds a worse blob and crosses default $0.50 cap
        with_usage(tool_calls(("add_primitive", {"kind": "cube", "name": "worse", "size": [1, 1, 1]})), 150_000, 0),
        AIMessage(content="Added worse."),
    ]
    critic_script = [
        with_usage(critique_message(7.0, [issue("tabletop", "low", "raise")]), 50_000, 0),
        with_usage(critique_message(5.0), 100_000, 0),
    ]

    result, _, builder, critic = request(
        tmp_path,
        [with_usage(spec_message(TABLE), 100_000, 0)],
        builder_script,
        critic_script,
        prices=prices,
    )

    assert result.stop_reason == "spend_budget"
    assert result.spend == pytest.approx(0.50)
    assert result.scores == (7.0, 5.0)
    assert (result.best_iteration, result.best_score) == (1, 7.0)
    assert len(critic.calls) == 2
    assert len(builder.calls) == 5
    assert not (result.run_folder / "iteration-3").exists()
    assert result.asset_path is not None and glb_node_names(result.asset_path) == {"leg", "tabletop"}
    summary = json.loads((result.run_folder / "summary.json").read_text())
    assert summary["stop_reason"] == "spend_budget"
    assert summary["spend"] == pytest.approx(0.50)


def test_stops_before_first_iteration_when_planner_hits_spend_cap(tmp_path):
    prices = {"scripted": ModelPrice(1.0, 0.0)}
    result, planner, builder, critic = request(
        tmp_path,
        [with_usage(spec_message(TABLE), 500_000, 0)],
        [],
        [],
        max_spend=0.25,
        prices=prices,
    )

    assert result.stop_reason == "spend_budget"
    assert result.asset_path is None
    assert result.scores == ()
    assert result.spend == pytest.approx(0.50)
    assert len(planner.calls) == 1
    assert not builder.calls
    assert not critic.calls
    assert (result.run_folder / "spec.json").is_file()
    assert not (result.run_folder / "iteration-1").exists()
    summary = json.loads((result.run_folder / "summary.json").read_text())
    assert (summary["stop_reason"], summary["asset_path"]) == ("spend_budget", None)
    assert summary["spend"] == pytest.approx(0.50)


def test_spend_config_validation_and_provider_prefix_lookup(tmp_path):
    with pytest.raises(ValueError, match="max_spend"):
        Settings(max_spend=-0.01)
    with pytest.raises(ValueError, match="non-negative"):
        ModelPrice(-1.0, 0.0)

    # Provider-prefixed key matches bare model name; unknown model contributes 0.0
    prices = {"anthropic:claude-sonnet-5-5": ModelPrice(10.0, 0.0)}
    result, _, _, _ = request(
        tmp_path,
        [with_usage(spec_message(TABLE), 10_000, 0)],
        [with_usage(BUILD_TABLE[0], 10_000, 0), *BUILD_TABLE[1:]],
        [with_usage(critique_message(8.0), 10_000, 0)],
        model_names=("claude-sonnet-5-5", "unknown-local", "anthropic:claude-sonnet-5-5"),
        prices=prices,
    )
    assert result.spend == pytest.approx(0.20)


def test_default_prices_cover_grok_with_provider_prefix(tmp_path):
    result, _, _, _ = request(
        tmp_path,
        [with_usage(spec_message(TABLE), 10_000, 0)],
        [with_usage(BUILD_TABLE[0], 10_000, 0), *BUILD_TABLE[1:]],
        [with_usage(critique_message(8.0), 10_000, 0)],
        model_names=("grok-4.7", "xai:grok-4.7", "grok-4.7"),
        prices=DEFAULT_PRICES,
    )
    # Three roles × 10k input tokens at $2 / million = $0.06
    assert result.spend == pytest.approx(0.06)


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
        "tool_calls": 3,
        "tool_errors": 0,
        "spend": 0.0,
        "error": None,
        "first_glb": str(folder / "first.glb"),
        "final_glb": str(folder / "final.glb"),
        "first_views": str(folder / "first_views.png"),
        "final_views": str(folder / "final_views.png"),
        "first_score": 8.0,
    }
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


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack_from(">II", data, 16)


def glb_node_translation(path: Path, name: str) -> list[float]:
    data = path.read_bytes()
    assert data[:4] == b"glTF"
    chunk_len = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(data[20 : 20 + chunk_len].decode("utf-8"))
    node = next(n for n in gltf.get("nodes", []) if n.get("name") == name)
    return list(node.get("translation", [0.0, 0.0, 0.0]))


def test_multi_iteration_run_records_first_pass_and_final_comparison(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("transform", {"name": "tabletop", "location": [0, 0, 0.72]})),
        AIMessage(content="Raised tabletop."),
    ]
    critic_script = [
        critique_message(5.0, [issue("tabletop", "too low", "move z to 0.72")]),
        critique_message(9.0),
    ]

    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    folder = result.run_folder
    assert (folder / "first.glb").read_bytes()[:4] == b"glTF"
    assert (folder / "final.glb").read_bytes()[:4] == b"glTF"
    assert (folder / "asset.glb").read_bytes() == (folder / "final.glb").read_bytes()
    assert (folder / "first_views.png").read_bytes() == (folder / "iteration-1" / "contact_sheet.png").read_bytes()
    assert (folder / "final_views.png").read_bytes() == (folder / "iteration-2" / "contact_sheet.png").read_bytes()
    assert png_size(folder / "first_views.png") == (1024, 1024)
    assert png_size(folder / "final_views.png") == (1024, 1024)
    assert glb_node_names(folder / "first.glb") == {"leg", "tabletop"}
    assert glb_node_names(folder / "final.glb") == {"leg", "tabletop"}
    first_tabletop = glb_node_translation(folder / "first.glb", "tabletop")
    final_tabletop = glb_node_translation(folder / "final.glb", "tabletop")
    assert first_tabletop != final_tabletop
    assert result.scores[0] == 5.0
    assert result.best_score == 9.0
    assert result.best_iteration == 2
    assert result.first_glb == folder / "first.glb"
    assert result.final_glb == folder / "final.glb"
    assert result.first_views == folder / "first_views.png"
    assert result.final_views == folder / "final_views.png"
    assert result.first_score == 5.0


def test_iteration_one_stop_still_records_both_sides_of_the_comparison(tmp_path):
    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], BUILD_TABLE, [critique_message(8.0)])

    folder = result.run_folder
    assert result.stop_reason == "converged"
    assert (folder / "first.glb").is_file()
    assert (folder / "final.glb").is_file()
    assert (folder / "first_views.png").read_bytes() == (folder / "final_views.png").read_bytes()
    assert glb_node_names(folder / "first.glb") == glb_node_names(folder / "final.glb") == {"leg", "tabletop"}
    assert glb_node_translation(folder / "first.glb", "tabletop") == glb_node_translation(folder / "final.glb", "tabletop")
    assert (folder / "asset.glb").read_bytes() == (folder / "final.glb").read_bytes()
    assert result.scores == (8.0,)
    assert result.best_iteration == 1


def test_final_comparison_uses_best_version_when_last_iteration_is_worse(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("add_primitive", {"kind": "cube", "name": "worse", "size": [1, 1, 1]})),
        AIMessage(content="Worse."),
    ]
    critic_script = [critique_message(7.0), critique_message(5.0)]

    result, _, _, _ = request(
        tmp_path, [spec_message(TABLE)], builder_script, critic_script, max_iterations=2
    )

    folder = result.run_folder
    assert result.stop_reason == "iteration_budget"
    assert result.best_iteration == 1
    assert glb_node_names(folder / "first.glb") == {"leg", "tabletop"}
    assert glb_node_names(folder / "final.glb") == {"leg", "tabletop"}
    assert "worse" not in glb_node_names(folder / "final.glb")
    assert (folder / "final_views.png").read_bytes() == (folder / "iteration-1" / "contact_sheet.png").read_bytes()
    assert (folder / "final_views.png").read_bytes() != (folder / "iteration-2" / "contact_sheet.png").read_bytes()
    assert (folder / "asset.glb").read_bytes() == (folder / "final.glb").read_bytes()


def test_failed_run_keeps_first_pass_and_final_artifacts_plus_the_error(tmp_path):
    builder_script = [
        *BUILD_TABLE,
        tool_calls(("add_primitive", {"kind": "cube", "name": "worse", "size": [1, 1, 1]})),
        AIMessage(content="Worse."),
    ]
    critic_script = [critique_message(7.0), AIMessage(content="not a critique")]

    result, _, _, _ = request(tmp_path, [spec_message(TABLE)], builder_script, critic_script)

    folder = result.run_folder
    assert result.stop_reason == "failed"
    assert result.error
    assert result.best_iteration == 1
    assert (folder / "first.glb").is_file()
    assert (folder / "final.glb").is_file()
    assert (folder / "first_views.png").is_file()
    assert (folder / "final_views.png").is_file()
    assert (folder / "asset.glb").read_bytes() == (folder / "final.glb").read_bytes()
    assert glb_node_names(folder / "first.glb") == {"leg", "tabletop"}
    assert glb_node_names(folder / "final.glb") == {"leg", "tabletop"}
    assert "worse" not in glb_node_names(folder / "first.glb")
    summary = json.loads((folder / "summary.json").read_text())
    assert summary["stop_reason"] == "failed"
    assert summary["error"] == result.error


def test_cli_defaults_each_role_to_grok(monkeypatch, tmp_path):
    from blender_gpp import cli
    from blender_gpp.asset_request import RunResult

    seen: list[tuple[str, str, str]] = []
    monkeypatch.setattr(cli, "load_dotenv", lambda: False)

    def fake_load(planner: str, builder: str, critic: str):
        seen.append((planner, builder, critic))
        return None

    monkeypatch.setattr(cli, "load_role_models", fake_load)

    async def fake_request(*a, **kw):
        return RunResult(
            run_folder=tmp_path / "run",
            stop_reason="converged",
            asset_path=tmp_path / "run" / "asset.glb",
            tool_calls=1,
            tool_errors=0,
        )

    monkeypatch.setattr(cli, "request_asset", fake_request)
    assert cli.main(["a table"]) == 0
    assert seen == [("xai:grok-4.7", "xai:grok-4.7", "xai:grok-4.7")]


def test_cli_prints_first_pass_and_final_paths_and_scores(tmp_path, monkeypatch, capsys):
    from blender_gpp import cli
    from blender_gpp.asset_request import RunResult

    run = tmp_path / "run"
    monkeypatch.setattr(cli, "load_dotenv", lambda: False)
    monkeypatch.setattr(cli, "load_role_models", lambda *a: None)

    async def fake_request(*a, **kw):
        return RunResult(
            run_folder=run,
            stop_reason="converged",
            asset_path=run / "asset.glb",
            tool_calls=4,
            tool_errors=0,
            scores=(5.0, 9.0),
            best_iteration=2,
            best_score=9.0,
            first_glb=run / "first.glb",
            final_glb=run / "final.glb",
            first_views=run / "first_views.png",
            final_views=run / "final_views.png",
            first_score=5.0,
        )

    monkeypatch.setattr(cli, "request_asset", fake_request)
    assert cli.main(["a table"]) == 0
    out = capsys.readouterr().out
    assert str(run / "first.glb") in out
    assert str(run / "final.glb") in out
    assert str(run / "first_views.png") in out
    assert str(run / "final_views.png") in out
    assert "first pass:" in out and "score 5" in out
    assert "final asset:" in out and "score 9" in out
