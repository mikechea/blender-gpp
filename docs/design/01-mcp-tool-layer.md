# 01 MCP tool layer

**Status:** Implemented. **Related:** ADR 0001, ADR 0003.

## Problem

A language model has to build 3D geometry in Blender. Blender's Python API (`bpy`) is huge, stateful, and context-dependent, and many operators silently do nothing when the context is wrong. The model needs an interface it can use reliably, from any MCP client, with mistakes that are cheap to recover from.

The core question is **tool granularity**: how much each tool does, and how many tools there are.

## Goals and non-goals

- **Goals:** a high tool-call success rate; errors the model can fix by itself; deterministic results; usable from any MCP client; testable without a model.
- **Non-goals:** exposing all of Blender; organic modeling (ADR 0002); multi-user scenes.

## Options considered

### Tool granularity

| Option | What it looks like | Strengths | Weaknesses |
| --- | --- | --- | --- |
| A. One `exec_python(code)` tool | The model writes arbitrary `bpy` code | Unlimited expressiveness; models know a lot of `bpy` | Models hallucinate API details that changed between Blender versions; errors are long tracebacks; arbitrary code execution is a security risk; hard to evaluate |
| B. Small typed primitives (chosen) | `add_primitive`, `transform`, `set_material`, `add_modifier`, ... | Schema-validated arguments; each call does one obvious thing; errors are short and specific; safe | Less expressive; more calls per asset; the tool designer has to anticipate what's needed |
| C. High-level semantic tools | `make_lighthouse()`, `add_window(wall)` | Very few calls | Doesn't generalize; it's really a library of templates, not a modeling tool |
| D. Many fine-grained tools (dozens) | One tool per operator | Full coverage | Tool selection accuracy drops as the tool list grows; long tool definitions cost tokens on every call |

**Chosen:** B, with A behind a flag (`BLENDER_GPP_EXEC_PYTHON=1`) so the two can be compared with the eval set later. The surface is ten scene tools plus `save_blend` and `load_blend`, which the graph uses for snapshots.

### Coordinate and sizing conventions

The biggest source of model errors in 3D isn't the API. It's spatial reasoning. Three conventions remove whole classes of mistakes:

| Convention | Alternative | Why |
| --- | --- | --- |
| A part's origin is its **bottom-center** | Blender's default, the geometric center | "Put the lamp on the tower" becomes `lamp.z = tower.top_z`. With centered origins the model has to add half of each part's height, and it often gets that wrong. |
| Arguments are **absolute sizes in meters** | Blender scale factors | A scale factor depends on the primitive's base size, which the model can't see. A size of `[1.2, 1.2, 6]` means what it says. |
| **Object scale stays 1**, with sizes baked into the mesh | Non-uniform object scale | Bevel widths and array offsets work in local space, so with non-uniform scale a 5 cm bevel comes out distorted. Baking the size in keeps every distance in real meters. |

### Error handling

| Option | Behavior | Trade-off |
| --- | --- | --- |
| Raise an exception and let MCP mark it `isError` | The client sees a failure | Some clients surface this to the user or drop the turn |
| Return `{error, hint}` as a normal result (chosen) | The model reads it and retries | Errors don't stop the run; the model has to be told to read hints |

Hints are written to be acted on. A typo like `towr` returns "did you mean 'tower'? existing parts: lamp, rock, roof, stripe, tower". Fuzzy matching against existing names turns an error that would otherwise loop into a one-step fix.

### Idempotency and updates

Calling `add_modifier` with a kind the part already has **updates** that modifier instead of stacking a second one. So "the bevel is too big" can be fixed by calling the same tool again, and the model never has to know about modifier stacks. The exception is boolean: it is applied immediately and the cutter part is deleted, because a cutter left in the scene would show up in renders and exports.

### Runtime

| Option | Strengths | Weaknesses |
| --- | --- | --- |
| `bpy` pip module, imported in-process (chosen, ADR 0003) | One process; plain pytest; no GUI | Pinned to the Python version of the `bpy` wheel (3.13 for bpy 5.3); no live viewport |
| Blender app plus a socket add-on (the common community approach) | Live viewport; uses the user's Blender | Two processes and a custom protocol; harder to test; needs the GUI running |
| `blender --background` subprocess for each call | Strong isolation | Seconds of startup per call; state has to round-trip through files |

`bpy` isn't thread-safe, so every tool is `async` and runs on the event loop's thread instead of in a worker pool. Blender also writes to file descriptor 1 from C code, which would corrupt the stdio JSON-RPC stream. MCP SDK 2.x already redirects that descriptor to stderr while serving, and the design relies on that.

## Risks

- **Expressiveness ceiling:** some assets need operations the primitives can't express (curves, extrusions). The mitigation is to measure failures in evals before adding tools, rather than adding them speculatively.
- **Global state:** one scene per server process. That's fine for a single client and wrong for many (see doc 07).
- **Tool-description drift:** behavior is explained in docstrings and the server instructions. If they diverge from the code, the model gets worse with no visible error.

## At larger scale

- Group tools by task, and give each agent only its subset. The builder already gets an allow-list.
- Version the tool schemas so that evals and recipe memory stay valid when tools change.
- Run one Blender process per session behind a pool (doc 07).

## Talking points

- **"How do you design tools for an LLM?"** Make each tool do one obvious thing, type the arguments, pick conventions that match how people describe space ("on top of"), return errors the model can act on, and keep the tool count small. The best tool design moves reasoning out of the model and into the interface.
- **"Why not just let the model write code?"** That's the expressiveness versus reliability trade-off. Code is more powerful but fails in ways that are hard to recover from, and it's a security problem. I kept it behind a flag so I can measure the difference rather than argue about it.
- **"What was the most impactful design decision?"** Bottom-center origins and absolute sizes. They don't make the model smarter; they make whole categories of spatial mistakes impossible.
- **"How do you test tools without a model?"** The tool layer is deterministic, so it gets plain unit tests against headless Blender (28 tests, about 2 seconds). Model behavior is measured separately, with evals.
