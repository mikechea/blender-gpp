import asyncio
import json
from pathlib import Path

from fakes import ScriptedChatModel, critique_message, issue, part, spec_message, tool_calls
from langchain_core.messages import AIMessage

from blender_gpp.asset_request import RoleModels, Settings
from blender_gpp.asset_server import build_asset_server
from blender_gpp.server import mcp as blender_mcp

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


def test_generate_asset_returns_first_pass_and_final_comparison(tmp_path):
    planner = ScriptedChatModel(script=[spec_message(TABLE)])
    builder = ScriptedChatModel(
        script=[
            *BUILD_TABLE,
            tool_calls(("transform", {"name": "tabletop", "location": [0, 0, 0.72]})),
            AIMessage(content="Raised tabletop."),
        ]
    )
    critic = ScriptedChatModel(
        script=[
            critique_message(5.0, [issue("tabletop", "too low", "move z to 0.72")]),
            critique_message(9.0),
        ]
    )
    server = build_asset_server(
        models=RoleModels(planner=planner, builder=builder, critic=critic),
        settings=Settings(run_root=tmp_path),
        blender=blender_mcp,
    )

    tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
    assert set(tools) == {"generate_asset"}
    assert tools["generate_asset"].input_schema["required"] == ["prompt"]

    result = asyncio.run(server.call_tool("generate_asset", {"prompt": "a small wooden table"}))

    assert not result.is_error
    assert [c.type for c in result.content] == ["image", "image", "text"]
    assert result.content[0].mime_type == "image/png"
    assert result.content[1].mime_type == "image/png"
    payload = json.loads(result.content[2].text)
    folder = Path(payload["run_folder"])
    assert folder.parent == tmp_path
    assert payload["stop_reason"] == "converged"
    assert payload["spend"] == 0.0
    assert payload["first_score"] == 5.0
    assert payload["final_score"] == 9.0
    assert payload["first_glb"] == str(folder / "first.glb")
    assert payload["final_glb"] == str(folder / "final.glb")
    assert payload["first_views"] == str(folder / "first_views.png")
    assert payload["final_views"] == str(folder / "final_views.png")
    assert (folder / "first.glb").read_bytes()[:4] == b"glTF"
    assert (folder / "final.glb").read_bytes()[:4] == b"glTF"
    assert (folder / "asset.glb").read_bytes() == (folder / "final.glb").read_bytes()
    assert (folder / "first_views.png").read_bytes() == (folder / "iteration-1" / "contact_sheet.png").read_bytes()
    assert (folder / "final_views.png").read_bytes() == (folder / "iteration-2" / "contact_sheet.png").read_bytes()
    assert (folder / "first_views.png").read_bytes() != (folder / "final_views.png").read_bytes()
    assert (folder / "iteration-1" / "scene.blend").is_file()
    assert json.loads((folder / "summary.json").read_text())["stop_reason"] == "converged"


def test_generate_asset_returns_both_sides_when_first_pass_is_the_final_asset(tmp_path):
    planner = ScriptedChatModel(script=[spec_message(TABLE)])
    builder = ScriptedChatModel(script=list(BUILD_TABLE))
    critic = ScriptedChatModel(script=[critique_message(8.0)])
    server = build_asset_server(
        models=RoleModels(planner=planner, builder=builder, critic=critic),
        settings=Settings(run_root=tmp_path),
        blender=blender_mcp,
    )

    result = asyncio.run(server.call_tool("generate_asset", {"prompt": "a small wooden table"}))

    assert [c.type for c in result.content] == ["image", "image", "text"]
    payload = json.loads(result.content[2].text)
    folder = Path(payload["run_folder"])
    assert payload["first_score"] == payload["final_score"] == 8.0
    assert payload["first_glb"] == str(folder / "first.glb")
    assert payload["final_glb"] == str(folder / "final.glb")
    assert (folder / "first_views.png").read_bytes() == (folder / "final_views.png").read_bytes()
    assert (folder / "first.glb").is_file() and (folder / "final.glb").is_file()
