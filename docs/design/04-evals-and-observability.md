# 04 Evals and observability

**Status:** Planned. **Related:** ADR 0004.

## Problem

Every interesting change to this system (a critic prompt, the number of views, the tool granularity, adding memory) affects quality in ways that one or two manual runs can't show. Model outputs are stochastic and the outputs are 3D assets, so there's no exact-match test. Without evals, every change is a guess. Without tracing, every failure is a mystery.

## Goals and non-goals

- **Goals:** a repeatable score per configuration; compare two variants with reasonable confidence; locate *where* a run failed; know cost and latency per asset.
- **Non-goals:** a public benchmark; human preference studies at scale.

## The eval set

About 20 prompts in three tiers. Each prompt lists the parts it must contain.

| Tier | Example | What it tests |
| --- | --- | --- |
| Easy | "a wooden crate", "a coffee mug" | Basic tool use, sizes, colors |
| Medium | "a table with a lamp on it" | Several parts, stacking, relative scale |
| Hard | "a low-poly lighthouse on a rock" | Many parts, spatial relations, silhouette |

The tiers matter because averages hide failures: a change can improve easy prompts while breaking hard ones.

## Metrics, and what each one is good for

| Metric | How | Strengths | Weaknesses |
| --- | --- | --- | --- |
| **Required parts present** | Compare scene part names and kinds against the prompt's list | Objective, free, deterministic | Says nothing about how the asset looks |
| **Judge score** | A separate vision model scores the final contact sheet against a rubric | Captures overall quality | Has known biases (below); costs money; noisy |
| **CLIP similarity** | Embedding similarity between the final render and the prompt | Cheap, independent of the critic's model family | Coarse; CLIP-style models are weak at counting and spatial relations ("on top of"), close to a bag-of-words |
| **Iterations to converge, revert rate, stop reason** | From run summaries | Shows loop dynamics directly | Not quality on its own |
| **Tool error rate** | Tool errors per tool call | Measures tool design (doc 01) | |
| **Cost and latency per asset** | Token usage and timing | Needed for every trade-off | |
| **Poly count** | From the scene | Checks the low-poly constraint | |

No single metric is trusted. A change is good if it improves the target metric **without** regressing the others.

## LLM-as-judge: known biases and mitigations

| Bias | What it means here | Mitigation |
| --- | --- | --- |
| **Self-preference** | A judge from the same model family as the critic may favor similar outputs | Use a different model or provider for the judge than for the critic |
| **Position bias** | In pairwise comparisons, preferring whichever is shown first | Run both orders and average |
| **Verbosity and leniency** | Generous scores; a skewed scale | A rubric with anchored descriptions for each score level |
| **Noise** | The same input gets different scores | Run each prompt 3 or more times; report the mean and spread |

**Calibration:** hand-label a small set (say 30 contact sheets) and check that the judge agrees with you before trusting it. If it doesn't, fix the rubric before running evals.

## Statistics: is a difference real?

With about 20 prompts and noisy scores, small differences are noise. Run each prompt several times, report the mean and spread per tier, and prefer **paired** comparisons (same prompts, both variants). A 0.2-point gain that disappears on reruns isn't a gain.

## Experiments the eval set enables

- Small typed tools versus `exec_python` (doc 01)
- One view versus four views; image only versus image plus scene graph (doc 03)
- Issue cap of 1, 3, or unlimited
- Critic model choice (doc 06)
- With and without recipe memory (doc 05)

## Observability

### Tracing options

| Option | Strengths | Weaknesses |
| --- | --- | --- |
| **LangSmith (chosen)** | Native LangGraph integration; nested traces of graph nodes, model calls, and tool calls; dataset and experiment features | Hosted; another account |
| Arize Phoenix | Runs locally; built on OpenTelemetry; free | More setup for LangGraph-specific views |
| Logs plus the run folder only | No dependency | No timeline view; hard to see a model's exact input |

Tracing is **optional**: the loop enforces its budget from its own token accounting, so turning tracing off never changes behavior.

### The run folder as the record

Every asset request writes its spec, each iteration's scene, contact sheet, critique, and tool calls, the final asset, and a summary. That gives two things:

1. **Debugging by eye:** flipping through the contact sheets shows how the loop behaved faster than any dashboard.
2. **Evals over stored runs:** new metrics can be computed over old runs without paying for them again.

## Risks

- **Overfitting to 20 prompts:** keep a few held-out prompts that are never used while tuning.
- **Judge drift:** a judge model update changes all scores. Pin model versions in eval runs and record them in results.
- **Cost:** each full eval run is about 20 prompts × 3 repeats × up to $0.50. Run quick subsets during development and the full set before conclusions.

## Talking points

- **"How do you evaluate a generative system with no right answer?"** Layer the metrics: objective checks (required parts), a calibrated LLM judge, cheap embedding similarity, and process metrics (iterations, errors, cost). No single number is trusted.
- **"What are the problems with LLM-as-judge?"** Self-preference, position bias, leniency, and noise. Use a different model family for the judge, anchored rubrics, repeated runs, and calibration against human labels.
- **"Why not use the judge inside the loop?"** Goodhart's law: once the loop optimizes the eval metric, the metric stops measuring quality. The loop has its own critic, and the judge only measures.
- **"How do you know a change helped?"** Paired comparison on the same prompts, several runs per prompt, results by tier, and a held-out set.
