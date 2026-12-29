---
name: verify-best-export
description: Formally check that the blender-gpp build loop exports the earliest best-scoring scene for every critic-score sequence in a small bound. Use when router, restore, or export code changes.
---

# Verify best export

Property: when a run records at least one critic score, `asset.glb` contains the parts saved at the earliest iteration whose score equals the maximum score.

Harm: the user receives a later scene while `summary.json` reports an earlier best score.

This check runs the real `request_asset` loop. It does not replace the loop with a hand-written model. Python has no project verifier that can execute `bpy`, so the check enumerates every score sequence inside the bound and inspects the exported GLB.

## Coverage

The check covers:

- `src/blender_gpp/build_loop.py`: `router`, `restore`, `export`, and `after_router`
- `src/blender_gpp/asset_request.py`: `request_asset`
- `src/blender_gpp/run_folder.py`: iteration scene and `asset.glb` paths

Sync commit: `a484d56c724cd3eba83e035a4e226534f600e161`

If any covered file changed after that commit, rerun the check. Move the sync commit forward only after the check passes and the script still matches the code.

## Bounds and assumptions

- Scores come from `{5.0, 7.0, 9.0}`.
- `max_iterations` is 3, `threshold` is 8, `plateau_patience` is 2.
- Planner, builder, and critic are scripted. The builder adds a part named `markN` on iteration N.
- The Blender server runs in-process through `blender_gpp.server.mcp`.
- Spend stays 0, so `spend_budget` is outside this check.
- Stdio transport, model quality, and renders as images are outside this check. Capture still renders, because the real loop does.

A pass covers those sequences only.

## Run

From the repo root, after `uv sync`:

```bash
uv run python .cursor/skills/verify-best-export/check_best_export.py
```

Exit code 0 and a final `passed` line mean every sequence in the bound exported the best iteration's parts. Exit code 1 prints `failed:` and the score sequence, the exported part names, and the part names saved at the best iteration.

The script is executable. The command above is the supported invocation.

## Read a failure

A failure is a real bug when the score sequence is valid and the exported names differ from `iteration-<best>/scene.json`. It is a checker bug when the scripted builder no longer adds `markN`, or when the router rules in `build_loop.router` changed on purpose.

Tell the failure as the score sequence, the stop the router chose, and which iteration's parts landed in `asset.glb`.

## Prove the check can fail

On a scratch copy of the tree, change `export` in `src/blender_gpp/build_loop.py` so it loads the last scored iteration instead of `best_iteration`. Rerun the check. It must fail. Restore the file and rerun. It must pass again.

Do not leave that scratch edit in the tree.

## Out of scope

The check does not prove plateau timing beyond the sequences above, spend accounting, planner retries, or that a GLB looks like the prompt. Those stay with pytest and the `verify-blender-gpp` skill.
