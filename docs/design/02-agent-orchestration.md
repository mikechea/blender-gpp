# 02 Agent orchestration

**Status:** Implemented ([#2](https://github.com/mikechea/blender-gpp/issues/2), [#3](https://github.com/mikechea/blender-gpp/issues/3)). **Related:** ADR 0001.

## Problem

Turning a prompt into an asset involves three different kinds of work: decomposing the prompt (what parts does a lighthouse have?), acting on it (dozens of tool calls), and judging the result from images. The question is how to structure the agents and the control flow so the system is reliable, debuggable, and cheap.

## Goals and non-goals

- **Goals:** each step can be inspected on its own; control flow is deterministic wherever possible; each role's model and prompt can be swapped independently; the whole loop is testable without API calls.
- **Non-goals:** agents negotiating with each other; dynamically spawning agents.

## Options considered

### Agent topology

| Option | Description | Strengths | Weaknesses |
| --- | --- | --- | --- |
| A. One ReAct agent | One model with all tools that plans, builds, renders, and judges in a single conversation | Simplest; shared context | Context grows with every image; the model grades its own work in the same context; it can skip rendering; hard to tell which behavior failed |
| B. Role pipeline in a state graph (chosen) | Planner, builder, capture, critic, and router as separate nodes with typed state | Each role has a focused prompt and minimal context; the critic is separate from the builder; control flow is explicit code | More pieces to build; information passing between roles has to be designed |
| C. Autonomous multi-agent chat | Agents talk freely (the supervisor or group-chat pattern) | Flexible | Non-deterministic control flow; expensive; hard to test; conversations loop |
| D. Hierarchical supervisor | An LLM supervisor decides which agent runs next | Adapts to the task | Routing becomes a model decision that can be wrong, for no benefit here because the order is always the same |

**Chosen:** B. The order of steps is known ahead of time, so an LLM shouldn't be deciding it. The rule of thumb: **use models for judgment, and code for control flow**.

### What decides the next step

| Decision | Made by | Why |
| --- | --- | --- |
| What parts the asset has | Planner (model) | Requires world knowledge |
| Which tool calls to make | Builder (model) | Requires spatial reasoning |
| Whether to render | **Code** (a fixed capture node) | Must happen every iteration; a model would sometimes skip it, breaking the loop without any error |
| How good the asset is | Critic (model) | Requires visual judgment |
| Whether to stop, patch, or revert | **Code** (router) | Thresholds and budgets are policy, not judgment |

### Framework

| Option | Strengths | Weaknesses |
| --- | --- | --- |
| LangGraph (chosen) | Explicit `StateGraph` with conditional edges; checkpointing; `interrupt()` for human approval; LangSmith tracing; MCP tool adapters | Framework concepts to learn; abstractions over model calls |
| Plain Python loop with a provider SDK | No dependencies; every step visible | Checkpointing, tracing, and retries have to be rebuilt by hand |
| Claude Agent SDK or OpenAI Agents SDK | Good single-agent loops; native tool use | Better suited to option A; multi-role graphs take more custom code |
| CrewAI and similar role frameworks | Fast to start with roles | Control flow is more implicit; harder to make deterministic |

LangGraph fits because the design is literally a graph with a loop, and its checkpointing lines up with the "best version" idea.

### Information passed between roles

What each role sees matters more than which model plays it:

- **Planner** gets the prompt (and, later, retrieved recipes). It produces the spec.
- **Builder, first iteration**, gets the whole spec. **Later iterations** get only the critique's issues, the current scene graph, and whether the last fix was reverted. It never sees earlier images, which keeps context small and stops it from rebuilding parts that are fine.
- **Critic** gets the contact sheet, the scene graph, and the spec. It never sees the builder's reasoning, so it judges the result, not the intent.

### Structured output between roles

The planner and critic return schema-validated structured output (via tool-use or JSON-schema modes), not prose. That makes the router's job a numeric comparison, makes the 3-issue cap enforceable, and turns every handoff into something a test can check.

## Graph

```mermaid
flowchart LR
    startNode([prompt]) --> planner
    planner --> builder
    builder --> capture
    capture --> critic
    critic --> router
    router -->|patch| builder
    router -->|revert| restore
    restore --> builder
    router -->|stop| finish[load best version and export]
```

State: prompt, spec, iteration, history of scores and issues, best score and iteration, last critique, reverted flag, spend, and tool error count.

## Testing

There's one seam: the asset-request entry point takes the role models and the Blender connection as inputs. Tests pass scripted fake chat models and an in-process Blender server, then check the run result and the run folder. That covers routing, reverts, caps, and budgets without spending anything on API calls or depending on graph internals.

## Risks

- **Information loss between roles:** the builder doesn't see the image, so it relies entirely on how good the critic's issues are. The mitigation is issue quality (doc 03) and the scene graph.
- **Builder runaway:** a confused builder can make dozens of calls. There is a per-iteration tool-call cap.
- **Framework lock-in:** the nodes are plain functions over typed state, so moving off LangGraph would only mean rewriting the wiring.

## At larger scale

- Run several builders in parallel on the same spec and let the critic pick the best (best-of-N).
- Add a human approval step with `interrupt()` after the planner, so the user can fix the spec before money is spent.
- Persist checkpoints so a crashed run can resume.

## Talking points

- **"Single agent or multi-agent?"** Multi-agent only where the roles need different context or different incentives. Here the critic must not share the builder's context, or it grades the builder's intent instead of the result. Everything else is code.
- **"What's the most common mistake in agent design?"** Letting the model control flow that should be deterministic. If a step must always happen, it shouldn't be a tool the model can choose to skip.
- **"Why LangGraph?"** The system is a loop with conditional edges, and LangGraph makes that explicit, checkpointable, and traceable. I'd be fine with a plain loop too, and I can say what I'd have to build myself.
- **"How do you test agents?"** Inject the models. With scripted fakes I can test every routing branch in seconds, deterministically. Model quality is a separate question, answered by evals.
