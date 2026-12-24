# 03 Vision feedback loop

**Status:** Implemented ([#3](https://github.com/mikechea/blender-gpp/issues/3), [#4](https://github.com/mikechea/blender-gpp/issues/4)). **Related:** ADR 0002, ADR 0004.

## Problem

The builder works blind: it places geometry from numbers and never sees what it made. A single pass produces assets with missing parts, floating pieces, and wrong proportions. The fix is a loop: render, have a vision model critique, patch, repeat. But naive feedback loops often **don't converge**. They oscillate (one fix undoes another), drift (each round changes things that were fine), or "converge" by lowering the bar.

This doc covers how to make the loop actually improve the asset and then stop.

## Why this can work at all

Research on LLM self-correction has found that models often fail to improve their reasoning when they critique their own output with no new information (Huang et al., 2023, "Large Language Models Cannot Self-Correct Reasoning Yet"). Loops like Self-Refine and Reflexion work best when the feedback carries **new information**.

This loop gets new information every iteration: the **render**. The builder reasons about coordinates; the critic sees pixels the builder never saw. That's an external verifier, not self-reflection. It also benefits from the **generator-verifier gap**: judging "the tower is floating above the rock" from an image is much easier than placing it correctly from numbers alone.

## Goals and non-goals

- **Goals:** the score improves from iteration to iteration; the loop stops quickly once it's good enough; one bad fix can't ruin the asset; the loop is bounded in cost.
- **Non-goals:** photorealism; organic shapes (ADR 0002, because critiques of organic shapes rarely translate into primitive-tool fixes).

## Design decisions and trade-offs

### 1. What the critic sees

| Option | Trade-off |
| --- | --- |
| A single perspective render | Cheap, but ambiguous: depth and contact ("is the lamp touching the tower?") can't be read from one view |
| **Four views in one contact sheet (chosen)** | Front, right, and top orthographic views at the **same scale**, plus a 3/4 perspective view. Orthographic views make proportions measurable and contact visible; one image keeps it to one vision input. Costs about 1.4k image tokens at 1024 px. |
| Separate images per view | Higher resolution per view, but more tokens and the views are harder to compare |
| Image plus the **scene graph and spec (chosen)** | The critic can name parts exactly and check sizes against numbers instead of estimating from pixels. Adds text tokens, but greatly improves how actionable the issues are. |

Rendering uses Blender's Workbench engine with flat colors, outlines, and cavity shading. It takes well under a second, and outlines make part boundaries obvious. Realistic lighting would make the critic's job harder.

### 2. What a critique looks like

| Option | Trade-off |
| --- | --- |
| Free-text feedback | Rich, but vague ("looks off"); the builder has to interpret it |
| The critic writes tool calls | Precise, but now there are two builders with different ideas |
| **Structured issues `{part, problem, suggested_fix}`, at most 3 (chosen)** | The critic says what's wrong and where; the builder decides how to fix it. The cap forces prioritization and prevents thrashing. |

Naming a **part** is the key constraint. It only works because the planner's spec gives every part a name that becomes the scene object's name. Shared names are what connect the planner, builder, critic, and scene.

### 3. How to score

A score from a model is noisy. A **fixed rubric** (all parts present, proportions, silhouette, colors) with sub-scores makes scores comparable across iterations and runs, and makes the critic reason criterion by criterion before giving an overall number.

### 4. Patch or rebuild

| Option | Trade-off |
| --- | --- |
| Rebuild from the spec each iteration | Clean state, but it throws away correct work and oscillates, since each rebuild makes new random mistakes |
| **Patch the existing scene using only the issues (chosen)** | Keeps what was right; changes are small and attributable. The risk is getting stuck in a bad local state, which is handled by reverting. |

### 5. Reverting to the best version

After every iteration the scene is saved. If a critique scores **below the best so far**, the best version is restored and the builder is told "your last fix made it worse; try something else." This makes the asset's quality **monotonic**: the exported asset is never worse than the best one seen. This one decision prevents the most common failure, where a bad fix compounds over the remaining iterations.

### 6. When to stop

| Stop condition | Default | Why |
| --- | --- | --- |
| Converged | Score of 8 or more | Good enough; polishing further costs money for small gains |
| Plateau | 2 iterations with no new best | The loop has stopped making progress |
| Iteration budget | 6 | A hard bound on latency |
| Spend budget | $0.50 | A hard bound on cost (doc 06) |

On any stop, the **best version** is exported, not the last iteration.

### 7. Keeping the goal fixed

The spec can't change during an asset request. A loop that can rewrite its own goal can "converge" by quietly lowering the bar, like dropping the lamp because placing it was hard. Revising the spec is a deliberate future experiment, not a default.

### 8. The critic doesn't see the eval metric

The loop stops based on the critic's rubric, never on the eval judge or CLIP score (ADR 0004). If the loop optimized against the eval metric, eval scores would rise without the assets getting better: Goodhart's law applied to agents.

## Failure modes and mitigations

| Failure | Symptom | Mitigation |
| --- | --- | --- |
| Oscillation | Scores bounce, for example 6, 7, 5, 7 | Revert to best version; plateau stop |
| Drift | Correct parts change | Patch only issues; the builder doesn't get the full spec after iteration 1 |
| Vague critique | The builder makes random changes | Structured, part-level issues; scene graph included |
| Optimistic critic | Scores 9 for a bad asset | Fixed rubric; evals with an independent judge reveal how the critic is calibrated |
| Harsh critic | Never converges | The plateau and budget stops bound the cost; calibrate the threshold against evals |
| Lowering the bar | Missing parts while scores rise | Spec fixed for the request; "all parts present" is a rubric criterion; evals check required parts without a model |

## How convergence will be measured

From the eval set (doc 04): the share of runs that converge, iterations needed to converge, score after each iteration (does it go up?), revert rate, and how the final judge score relates to the critic's score (is the critic calibrated?).

## Talking points

- **"Can LLMs self-correct?"** Not reliably from their own reasoning alone. They can when the feedback carries new information. Here the render is an external signal the builder never saw, and judging an image is easier than generating geometry, which is the generator-verifier gap.
- **"How do you stop a feedback loop from oscillating?"** Keep a best version and revert when the score drops; make fixes small and targeted; cap issues; stop on a plateau. Quality never goes down.
- **"How do you avoid reward hacking in an agent loop?"** Keep the goal fixed, keep the loop's metric separate from the eval metric, and include objective checks (required parts) that a model can't argue with.
- **"What made the critiques actionable?"** Shared part names across the planner, scene, and critic, plus giving the critic the scene graph so it can say "tower is 4 m tall, should be about 6 m" instead of "tower looks short".
- **"Why four views?"** One perspective image hides depth and contact. Orthographic views at a shared scale make proportions measurable, and putting them in one image keeps token costs down.
