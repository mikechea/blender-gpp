# blender-gpp verification map

This directory is the maintained source for verifying the user-facing behavior of blender-gpp. Read this index before driving the app, then use the matching feature file as the recipe.

## Baseline preconditions

- Run commands from the repo root after `uv sync`.
- Choose `RUN_ID=$(date +%Y%m%d-%H%M%S)` and set `EVIDENCE=/tmp/blender-gpp-verify/evidence/$RUN_ID` and `WORK=/tmp/blender-gpp-verify/work/$RUN_ID`.
- Run `uv run python .cursor/skills/verify-blender-gpp/scripts/drive_mcp.py doctor` and require `"ok": true`.
- Each primitive session starts from an empty scene. The server calls `reset_scene` on startup.
- CLI and `generate_asset` runs need `ANTHROPIC_API_KEY`. If it is missing, record those entry points as blocked.
- Never drive a server that was not started by this verification run.

## Driving conventions

- Start every recipe from a fresh session unless its preconditions say otherwise.
- Call tools by the names in `src/blender_gpp/server.py` and `generate_asset` on the asset server.
- Keep part names, sizes, and paths literal.
- Run MCP actions through `scripts/drive_mcp.py session`.
- Run the prompt-to-asset command as `uv run blender-gpp`.
- Use a fresh part name when a journey needs an empty scene. Do not reuse a live server from an earlier feature.

## Proof and skip reporting

- Capture the tool call and the resulting `list_scene`, file, or CLI output.
- MCP proof includes the transcript JSON.
- Render proof includes a PNG contact sheet.
- Export proof includes a `.glb` whose header is `glTF`.
- CLI proof includes the command, stdout, stderr, exit code, and `summary.json`.
- Record the feature ID and entry point with every artifact.
- Report a blocked path with the missing precondition. Do not report it as verified through a different path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with drive_mcp` starts with `Preconditions:` and uses labeled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

## Features

- [Build a part](./build-part.md) covers adding a named primitive, reading it back, and rejecting a duplicate name.
- [Render and export](./render-export.md) covers the contact sheet and the `.glb` export.
- [CLI asset run](./cli-asset.md) covers `uv run blender-gpp` from a prompt to a run folder.
- [Generate asset](./generate-asset.md) covers the asset-request MCP tool `generate_asset`.
