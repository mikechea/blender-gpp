# Plan: Blender MCP Multi-Agent Asset Builder

A headless Blender MCP server with small primitive tools, plus a LangGraph planner/builder/critic loop that renders previews and converges on a low-poly asset. Then evals, LangSmith tracing, and recipe memory. Each phase is a way to learn one AI concept: tool design, vision feedback loops, multi-agent orchestration, evals, and retrieval.

Vocabulary is in `GLOSSARY.md`. Hard-to-reverse decisions are in `docs/adr/`. Design docs with trade-offs for each major area are in `docs/design/`.

## Architecture

```mermaid
flowchart LR
    User["Prompt"] --> Planner
    Memory[(RecipeStore)] --> Planner
    Planner -->|"spec of named parts"| Builder
    Builder -->|primitive tool calls| BlenderServer["Blender MCP server, bpy headless"]
    Builder --> Capture["fixed nodes: render_views + list_scene"]
    Capture --> Critic
    Critic -->|"rubric score + up to 3 issues"| Router
    Router -->|"patch with issues"| Builder
    Router -->|"score dropped"| Revert[restore best version]
    Revert --> Builder
    Router -->|"converged, plateau, or budget"| Export[export_glb]
    Export --> Memory
```

## Roadmap

| Phase | Concept | Status |
| --- | --- | --- |
| Project setup: uv, Python 3.13, bpy 5.3, MCP SDK 2.x, pytest | | Done |
| Blender MCP server with primitive tools and tests | Tool design | Done |
| Build loop ([#1](https://github.com/mikechea/blender-gpp/issues/1)): one-pass build ([#2](https://github.com/mikechea/blender-gpp/issues/2)), critique and patch ([#3](https://github.com/mikechea/blender-gpp/issues/3)), best version and plateau ([#4](https://github.com/mikechea/blender-gpp/issues/4)); spend budget ([#5](https://github.com/mikechea/blender-gpp/issues/5)) | Orchestration, vision loops | Done |
| First-pass vs final comparison ([#12](https://github.com/mikechea/blender-gpp/issues/12)) | Vision loops | Done |
| Wrap the loop as an asset-request MCP tool ([#13](https://github.com/mikechea/blender-gpp/issues/13)); long-running caps and progress ([#14](https://github.com/mikechea/blender-gpp/issues/14)) | MCP | In progress |
| Eval set, judge, and CLIP metrics | Evals | Not started |
| Recipe memory | Retrieval | Not started |
| `exec_python` granularity experiment | Tool design | Not started |

## Decisions

- Two MCP layers: a primitive tools server, plus the loop wrapped as one asset-request tool. The CLI comes first (ADR 0001).
- `bpy` pip module in a Python 3.13 venv (ADR 0003). Workbench previews with flat colors, outlines, and cavity shading.
- Claude Sonnet for every role, configurable per role. LangSmith tracing.
- Assets are low-poly hard-surface only (ADR 0002). Meters, Z-up, base at z=0, origin at bottom-center.
- The spec is a list of named parts, fixed for the whole asset request.
- The builder patches after the first build. Tool errors return `{error, hint}`.
- Render and scene capture are fixed graph nodes, not model-chosen tools.
- The critic sees the contact sheet, the scene graph, and the spec. It returns a rubric score and at most 3 `{part, problem, suggested_fix}` issues.
- Stop on a score of 8 or more, a plateau of 2 iterations, or the budget (6 iterations or $0.50, from token counts times a price table). Revert to the best version on a score drop.
- Outputs go in `runs/<timestamp>-<slug>/`.
- Evals: 20 prompts in easy, medium, and hard tiers with required parts. The judge and CLIP are used only in evals, never in the loop (ADR 0004).
- Memory: converged runs only, Chroma with fastembed, top 3 to the planner only.
- Tests: pytest on the tool layer against headless `bpy`. The build loop is tested through the asset-request entry point with scripted fake models and the in-process Blender server. Real model quality is measured only by evals.

## Primitive tools

`add_primitive`, `transform`, `delete`, `duplicate`, `set_material`, `add_modifier` (bevel, decimate, boolean, array, subdivision), `reset_scene`, `export_glb`, `list_scene`, and `render_views`. The graph also uses `save_blend` and `load_blend` to snapshot and revert to the best version. The builder is only given the modeling subset. `exec_python` sits behind the `BLENDER_GPP_EXEC_PYTHON=1` flag and is off by default.

## Stretch ideas

- Parallel candidate builds with best-of-N selection by the critic
- A human-in-the-loop approval step using LangGraph `interrupt()`
- Asset constraints such as a poly budget or game-ready export
