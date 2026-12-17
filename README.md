# blender-gpp

An MCP server that turns Blender into tools any AI client can use, plus a multi-agent loop that builds 3D assets from a text prompt, looks at its own renders, and fixes what's wrong.

> "a low-poly lighthouse on a rock" → a `.glb` file

![Four-view contact sheet of a low-poly lighthouse built through the MCP tools](docs/images/lighthouse-contact-sheet.png)

*A lighthouse built entirely through the MCP tools. This four-view contact sheet is what the vision critic sees: three orthographic views at the same scale (so proportions can be compared) and a 3/4 perspective view.*

## Why this project

This is a learning project for the core ideas behind AI agents, built around one hard problem: **making a vision feedback loop actually converge.**

- **Tool design:** how small, typed tools with good conventions make a model reliable
- **Multi-agent orchestration:** separate planner, builder, and critic roles in a LangGraph state graph
- **Vision feedback loops:** render, critique, patch, revert, and stop
- **Evals:** LLM-as-judge, CLIP, and objective checks for a task with no single right answer
- **Retrieval:** reusing past successful builds as few-shot examples

The [design docs](docs/design/) explain the trade-offs behind each of these.

## How it works

```mermaid
flowchart LR
    prompt["Prompt"] --> planner[Planner]
    planner -->|"spec of named parts"| builder[Builder]
    builder -->|"primitive tool calls"| blender["Blender MCP server, headless bpy"]
    builder --> capture["Render 4 views + scene graph"]
    capture --> critic[Vision critic]
    critic -->|"rubric score + up to 3 issues"| router{Router}
    router -->|patch| builder
    router -->|"score dropped: revert"| builder
    router -->|"converged, plateau, or budget"| export["Export best version as .glb"]
```

1. The **planner** breaks the prompt into named parts (tower, rock, lamp, roof), each with a primitive kind, size, color, and position relative to the other parts.
2. The **builder** places the parts with small typed tools.
3. Every iteration, the scene is **rendered from four views** and its scene graph is captured. This is a fixed step, never left to the model.
4. The **critic** scores the result against a fixed rubric and names up to three issues, each pointing at a specific part.
5. The **router** stops if the asset is good enough, has stopped improving, or is out of budget. Otherwise the builder patches only the named issues. If a fix makes things worse, the scene reverts to the best version so far.
6. The best version is exported as `.glb`.

## Status

| Piece | Status |
| --- | --- |
| Blender MCP server with primitive tools and tests | Done |
| Build loop and `blender-gpp` command ([#1](https://github.com/mikechea/blender-gpp/issues/1)) | In progress |
| Asset-request MCP tool, evals, recipe memory | Planned |

See the [plan](docs/plan.md) for the full roadmap.

## Quick start

Requirements: [uv](https://docs.astral.sh/uv/) on an Apple Silicon Mac, x86-64 Linux, or Windows (the platforms the `bpy` wheel supports). uv installs Python 3.13 if needed, and Blender itself doesn't need to be installed, because the `bpy` module comes from PyPI.

```bash
git clone https://github.com/mikechea/blender-gpp.git
cd blender-gpp
uv sync
uv run pytest
```

### Turn a prompt into an asset

Put `ANTHROPIC_API_KEY=...` in a `.env` file in the repo folder (it is git-ignored), then:

```bash
uv run blender-gpp "a low-poly lighthouse on a rock"
```

The planner writes a spec, the builder builds it with the primitive tools, and the scene is exported. The command prints the run folder, the stop reason, and the asset path. Each run folder, `runs/<timestamp>-<slug>/`, holds `spec.json`, `iteration-1/tool_calls.json` (every builder tool call with its result), `asset.glb`, `summary.json`, and `server.log`.

There is no critic yet, so every asset request is a single iteration: a successful run stops with `iteration_budget`, and a run that can't finish (the planner returns an invalid spec twice, or the Blender server fails) stops with `failed`.

Each role's model is a `provider:model` string for LangChain's `init_chat_model`, Claude Sonnet by default: `--planner-model anthropic:claude-sonnet-5-5 --builder-model ...`. Other providers need their LangChain package installed (for example `langchain-aws` for `bedrock_converse:...`). Set the standard `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` variables to trace runs to LangSmith; nothing else changes without them.

### Use the Blender tools from an MCP client

The server speaks MCP over stdio, so it waits silently for a client rather than doing anything on its own.

To try the tools interactively in the MCP Inspector, run this from the repo folder and click **Connect** in the browser tab that opens:

```bash
npx @modelcontextprotocol/inspector uv run blender-gpp-server
```

To add it to Claude Desktop, Cursor, or another MCP client, use a config like this, replacing `/path/to/blender-gpp` with the absolute path to your clone:

```json
{
  "mcpServers": {
    "blender-gpp": {
      "command": "uv",
      "args": ["--directory", "/path/to/blender-gpp", "run", "blender-gpp-server"]
    }
  }
}
```

Then ask the client something like "build a low-poly lighthouse on a rock, render it, and export it to ~/lighthouse.glb".

## Tools

| Tool | What it does |
| --- | --- |
| `add_primitive` | Add a named cube, cylinder, cone, sphere, plane, or torus at an absolute size in meters |
| `transform` | Move, rotate (degrees), or resize a part |
| `duplicate` | Copy a part, with its color and modifiers, at an offset |
| `delete` | Remove a part |
| `set_material` | Set a flat hex color and roughness |
| `add_modifier` | Bevel, decimate, array, or subdivision (calling again updates it), or a boolean union, difference, or intersect |
| `list_scene` | Every part's size, position, color, modifiers, poly count, and world bounds |
| `render_views` | A labeled 2x2 contact sheet: front, right, top, and 3/4 |
| `export_glb` | Export the scene with modifiers applied |
| `reset_scene` | Start from an empty scene |
| `save_blend` / `load_blend` | Snapshot and restore the scene, which the build loop uses to revert to the best version |

Conventions that make models more reliable:
- Units are meters, Z is up, and angles are in degrees.
- Each part's origin is its **bottom-center**, so "the lamp sits on the tower" means the lamp's z equals the top of the tower.
- Sizes are absolute, and object scale always stays 1.
- Errors come back as `{error, hint}`, for example: `no part named 'towr'` with the hint `did you mean 'tower'? existing parts: lamp, rock, roof, stripe, tower`.

A raw `exec_python` tool exists for comparing tool designs. It is off by default and turns on with `BLENDER_GPP_EXEC_PYTHON=1`.

## Project layout

```
src/blender_gpp/
  scene.py          Blender operations behind the tools (no MCP code)
  server.py         MCP server: tool definitions and error handling
  asset_request.py  Entry point: prompt, settings, role models, Blender server -> run result
  build_loop.py     LangGraph build loop: prepare scene, planner, builder, export
  planner.py        Spec as structured output, retried once with the rejection reason
  builder.py        Tool-calling builder bound to the modeling tools, capped per iteration
  blender.py        MCP client side: Blender tools adapted to LangChain tools
  cli.py            The blender-gpp command
tests/              Tool-layer tests, and build-loop tests with scripted fake models
docs/
  plan.md      Architecture, decisions, roadmap
  design/      Design docs with trade-offs for each major area
  adr/         Records of decisions that are hard to reverse
GLOSSARY.md    Project vocabulary
```

## Documentation

- [Design docs](docs/design/): trade-offs for tool design, orchestration, the vision feedback loop, evals, memory, cost, and serving
- [Plan](docs/plan.md): architecture, decisions, and roadmap
- [Architecture decision records](docs/adr/)
- [Glossary](GLOSSARY.md)

## Built with

[Blender Python API (`bpy`)](https://docs.blender.org/api/current/) · [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) · [LangGraph](https://langchain-ai.github.io/langgraph/) · [uv](https://docs.astral.sh/uv/)
