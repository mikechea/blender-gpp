# CLI asset run

The CLI turns a text prompt into a run folder with a spec, contact sheets, and `asset.glb`.

## Sub-features

- `cli-help` prints the `blender-gpp` usage without starting a build.
- `cli-run` builds one asset and prints the run folder, stop reason, score, spend, and asset path.
- `cli-artifacts` leaves `summary.json`, `spec.json`, and `asset.glb` in the run folder.

## How to get to it (user POV)

- Run `uv run blender-gpp "a low-poly lighthouse on a rock"` from the repo root, after putting `ANTHROPIC_API_KEY` in `.env`.

## Driving it with drive_mcp

Preconditions:

- Doctor reports `"ok": true`.
- `ANTHROPIC_API_KEY` is set in the environment or in `.env`. If it is missing, stop and report `cli-run` as blocked.
- `--run-root` points at `$WORK/runs`.

- **Help.** Run `uv run blender-gpp --help`. Exit code `0`, and stdout names the prompt argument and `--run-root`.
- **Build.** Run `uv run blender-gpp "a low-poly cube" --run-root "$WORK/runs" --max-iterations 1`. Exit code `0` unless the stop reason is `failed`. Stdout includes `run folder:`, `stop reason:`, `score:`, `spend:`, and `asset:`.
- **Inspect the run folder.** Read the printed run folder. `summary.json` repeats the stop reason. `asset.glb` starts with `glTF` when an asset path was printed. `iteration-1/contact_sheet.png` is a PNG when the first capture finished.
- **Proof.** Copy stdout to `$EVIDENCE/cli-asset-stdout.txt` and copy `summary.json`, `asset.glb`, and the contact sheet into `$EVIDENCE`.

## Gotchas

- A missing API key fails the model call. Report the path as blocked. Do not substitute a primitive-server build for this journey.
- `--max-iterations 1` still spends model tokens. Keep the prompt short.
- The default run root is `runs/` in the repo. Always pass `--run-root` so the proof stays in `$WORK`.
- Exit code `1` with stop reason `failed` is a failed journey, even if a run folder exists.
