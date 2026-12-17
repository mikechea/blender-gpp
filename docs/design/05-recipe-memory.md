# 05 Recipe memory

**Status:** Planned.

## Problem

Every asset request starts from nothing. If the system built a good lighthouse yesterday, it should do better on "a lighthouse on a cliff" today: a better plan on the first try, fewer iterations, lower cost. The question is how to reuse past successes without teaching the system its past mistakes.

## Goals and non-goals

- **Goals:** fewer iterations and lower cost on prompts similar to past ones; no regression on new prompts; a measurable effect.
- **Non-goals:** remembering users; storing assets for download; training the model.

## Options considered

### How the system learns

| Option | Strengths | Weaknesses |
| --- | --- | --- |
| **Retrieval of past runs as few-shot examples (chosen)** | No training; improves immediately; easy to inspect and remove bad entries | Bounded by context size; quality depends on what's stored |
| Fine-tuning on successful runs | Bakes knowledge into weights; no prompt overhead | Needs much more data than this project produces; slow to iterate; hard to undo |
| A hand-written template library | Reliable for covered objects | Doesn't generalize; it's manual work, not learning |
| Nothing (the baseline) | Simple | No improvement over time |

For a system that produces a few successful runs a day, retrieval is the only option with enough data to work.

### What to store

| Option | Trade-off |
| --- | --- |
| Every run | More data, but failed runs teach the planner bad decompositions |
| **Converged runs only (chosen)** | Smaller, higher-quality store |
| Converged runs plus "lessons" extracted from failures | Potentially powerful (Reflexion-style), but lessons are model-written and can be wrong. A later experiment. |

Each **recipe** contains the prompt, the spec, the builder's tool-call sequence, and the final score.

### Who uses the memory

| Option | Trade-off |
| --- | --- |
| **Planner only (chosen)** | A good spec is the highest-leverage input; one variable to measure |
| Builder too | Could replay tool sequences, but long examples bloat context and encourage copying coordinates instead of reasoning |
| Critic | Risky: past assets could bias the critic toward "looks like before" instead of "matches this prompt" |

### Retrieval

| Choice | Option | Why |
| --- | --- | --- |
| Embedding model | Local small model via fastembed | No second API provider; prompts are short, so a small model is enough |
| Vector store | Chroma, local | No infrastructure; enough for thousands of recipes |
| What gets embedded | The prompt text | Short prompts embed well; also embedding the spec is an option if prompt-only retrieval misses |
| How many results | Top 3, with a similarity threshold | Enough to show patterns without crowding the context; the threshold keeps irrelevant examples out |

The similarity threshold matters as much as top-k: retrieving "a coffee mug" for "a lighthouse" is worse than retrieving nothing.

## Risks

- **Copying instead of adapting:** the planner reproduces a retrieved spec even when the prompt differs ("lighthouse on a cliff" comes out with a rock). The prompt should present examples as references, and evals should include near-miss prompts.
- **Error amplification:** a bad recipe that slipped through gets retrieved repeatedly and spreads its mistakes. Store only converged runs, and make entries easy to delete.
- **Stale recipes:** a tool or convention change makes old tool sequences invalid. Version recipes by tool-schema version and filter on retrieval.
- **No measurable gain:** possible if the planner is already good. That's still a valid result; report it.

## How it will be measured

Using the eval set (doc 04), with memory on and off: iterations to converge, cost per asset, first-iteration score, and final judge score. Include prompts similar to stored recipes and prompts unlike anything stored, to check that new prompts don't regress.

## At larger scale

- Hybrid retrieval (keyword plus embeddings) for object names that embeddings blur together
- Re-rank results by score, not just similarity
- Share a recipe store across users, with moderation, so quality improves for everyone

## Talking points

- **"RAG or fine-tuning?"** Retrieval when data is small, changes often, or needs to be inspected and removed. Fine-tuning when you have lots of consistent data and the prompt overhead is a real cost. This project produces a few good runs a day, so retrieval wins.
- **"What can go wrong with RAG?"** Irrelevant retrievals (fix with a similarity threshold), bad entries that spread their mistakes (filter what you store), the model copying instead of adapting, and stale content. The retrieval step needs evals just like the generation step.
- **"Why only the planner?"** It's the highest-leverage step, and limiting memory to one role keeps the experiment clean: one variable changed, one effect measured.
