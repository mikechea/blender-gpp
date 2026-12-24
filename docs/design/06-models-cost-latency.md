# 06 Models, cost, and latency

**Status:** In progress ([#5](https://github.com/mikechea/blender-gpp/issues/5)). Spend is tracked from token usage and the loop stops at `--max-spend`; the rest of this doc (model choice, caching, latency) is still design.

## Problem

Each asset request makes many model calls: one planner call, several builder turns per iteration, and one vision critique per iteration, for up to six iterations. The choice of models decides quality, cost, and latency, and an unbounded loop can spend without limit. This doc covers model choice per role, where tokens go, and how the budget is enforced.

## Goals and non-goals

- **Goals:** predictable cost per asset; good quality where it matters most; models can be swapped per role.
- **Non-goals:** optimizing to the cent; serving at high volume (doc 07).

## Model choice per role

| Role | What it needs | Starting choice | Alternatives worth testing |
| --- | --- | --- | --- |
| Planner | World knowledge, decomposition, structured output | Claude Sonnet | A larger model, since it's only one call per request |
| Builder | Reliable tool calling, spatial arithmetic, many turns | Claude Sonnet | A smaller, faster model if the tool error rate stays low |
| Critic | Vision, careful judgment, structured output | Claude Sonnet | A stronger vision model; a different provider to compare |

**Why one provider to start:** one API key, one set of quirks, and simpler debugging. Each role's model is a setting, so testing a mix later is a config change measured with evals, not a rewrite.

**Local models:** on a 16 GB laptop, local vision models are much weaker judges than frontier models, and the critic is the bottleneck for convergence. Local models are an experiment for the builder role, not the critic.

## Where the tokens go

Rough shape of one iteration (an order-of-magnitude estimate, not a measurement):

| Item | Approximate size | Notes |
| --- | --- | --- |
| Tool definitions plus system prompt (builder) | About 2-3k tokens, on every builder turn | Repeated prefix, so a good fit for prompt caching |
| Builder turns | Several turns per iteration; inputs grow with each tool result | The largest cost driver on the first iteration |
| Contact sheet | About 1.4k tokens per 1024 px image (Anthropic counts roughly width × height / 750) | One per critique |
| Scene graph plus spec (critic) | About 1-2k tokens | Grows with part count |
| Critic output | A few hundred tokens | Structured, capped at 3 issues |

Implications:
- **Patching is cheaper than rebuilding**: later iterations make a handful of tool calls, not dozens.
- **Prompt caching** on the static prefix (tools plus system prompt) cuts repeated input cost; with caching, cached input tokens are billed at a fraction of the normal rate.
- **Image resolution is a direct cost lever**: going from 1024 px to 768 px cuts image tokens by roughly 44%. Measure whether the critic still sees what it needs before changing it.

## Budget enforcement

| Option | Strengths | Weaknesses |
| --- | --- | --- |
| No budget | Simple | One confused run can be expensive |
| Iteration cap only | Simple; bounds latency | Doesn't bound cost: a 40-call iteration costs much more than a 5-call one |
| **Iteration cap, spend cap, and per-iteration tool-call cap (chosen)** | Bounds latency, total cost, and a runaway builder | Needs token accounting |
| Spend from the tracing platform | No code | Makes enforcement depend on tracing being on |

Spend is computed from **every model response's token usage times a price table in config**, so it works with tracing off and can be tested with fake models that report token usage. The budget is checked **before** each iteration, so the loop never starts an iteration it can't pay for.

**Graceful degradation:** hitting a budget still exports the best version so far, with stop reason `spend_budget` or `iteration_budget`. The user gets an asset and an honest reason why it stopped.

## Latency

| Source | Typical scale | Lever |
| --- | --- | --- |
| Rendering four views | About 2 seconds total on an M1 | Lower resolution; fewer views |
| Builder turns | Seconds per turn; serial | Fewer, more capable tool calls; a faster model |
| Critique | Seconds | Smaller image |
| Whole request | Tens of seconds to a few minutes | Converge in fewer iterations (memory, better critiques) |

The biggest latency lever is **converging in fewer iterations**, which is also the biggest cost lever. That's why convergence quality (doc 03) is the core problem.

## Risks

- **Provider changes:** price and model updates change cost and behavior. Keep prices in config and pin model versions in eval runs.
- **Hidden cost growth:** tool results accumulate in the builder's context within an iteration. Keep tool results compact (the tool layer returns short JSON).

## Talking points

- **"How do you choose models for an agent system?"** Per role, by what the role needs: the planner needs knowledge, the builder needs reliable tool calls, the critic needs vision and judgment. Start with one strong model everywhere, then downgrade roles one at a time while watching evals.
- **"How do you control the cost of an agent loop?"** Hard caps on iterations, spend, and tool calls per iteration; compute spend from token usage so it doesn't depend on observability tooling; prompt caching on static prefixes; and, the biggest lever, converging in fewer iterations.
- **"What happens when the budget runs out?"** Degrade gracefully: return the best version so far with a clear stop reason, never an error with nothing.
