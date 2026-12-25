# Blender Agent

Turns a text prompt into a 3D asset file by having agents build in Blender, look at rendered previews, and fix what's wrong.

## Language

**Asset**:
A low-poly, hard-surface 3D model composed of primitives, modifiers, and flat colors, delivered as a single file.
_Avoid_: Model, mesh, object (an asset contains many objects)

**Primitive Tool**:
A small, single-purpose operation on the scene that a model can call directly.
_Avoid_: Command, action, function

**Asset Request**:
A single high-level ask, a prompt in and an asset out, with the build loop hidden from the caller.
_Avoid_: Job, task, generation

**Spec**:
The planner's list of parts that an asset should contain.
_Avoid_: Plan, blueprint, design

**Part**:
A named piece of an asset with a primitive kind, rough dimensions, color, and spatial relation to other parts.
_Avoid_: Component, object, piece

## The loop

**Iteration**:
One build, render, and critique cycle on an asset.
_Avoid_: Round, step, pass

**Critique**:
The critic's rubric score and its part-level issues for one iteration.
_Avoid_: Feedback, review, evaluation (evaluation is reserved for evals)

**Issue**:
One problem in a critique, naming a part, what is wrong with it, and a suggested fix.
_Avoid_: Bug, defect, finding

**Rubric**:
The fixed criteria the critic scores against: all parts present, proportions, silhouette, colors.
_Avoid_: Checklist, criteria

**Best Version**:
The saved scene with the highest critique score so far in an asset request.
_Avoid_: Checkpoint, snapshot

**First Pass**:
Iteration 1 of an asset request, after the first build, render, and critique.
_Avoid_: Draft, initial build, first attempt

**Final Asset**:
The best version exported at the end of an asset request.
_Avoid_: Last iteration, output, product

**Comparison**:
The first pass and the final asset shown together, with both contact sheets, both `.glb` files, and both critique scores.
_Avoid_: Diff, before/after, A/B

**Converged**:
The state where the critique score reaches the threshold; the loop also stops on a plateau or when the budget runs out.
_Avoid_: Done, finished

**Budget**:
The hard cap on iterations and API spend for a single asset request.
_Avoid_: Limit, quota

**Run**:
The recorded outputs of one asset request: its spec, every iteration's render and critique, and the final asset.
_Avoid_: Session, job, log

**Recipe**:
A converged run's prompt, spec, builder tool calls, and score, kept so the planner can reuse it on similar prompts.
_Avoid_: Template, example, memory entry
