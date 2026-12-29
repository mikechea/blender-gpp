# Generate asset

`generate_asset` lets an MCP client turn a prompt into a first-pass and final comparison: two contact sheets plus JSON with scores, paths, stop reason, spend, and the run folder.

## Sub-features

- `generate-call` returns images and the comparison JSON for one prompt.
- `generate-artifacts` writes the same run-folder layout as the CLI.

## How to get to it (user POV)

- Start `uv run blender-gpp-asset-server` from an MCP client and call `generate_asset` with a prompt.
- Use the MCP Inspector command in the README.

## Driving it with drive_mcp

Preconditions:

- Doctor reports `"ok": true`.
- `ANTHROPIC_API_KEY` is set. If it is missing, stop and report `generate-call` as blocked.
- The asset server writes runs under the repo `runs/` directory. Record that path from the result JSON.

- **Call the tool.** Start an asset session and send `{"tool":"generate_asset","arguments":{"prompt":"a low-poly cube"}}`. The result contains image content and a JSON object with `stop_reason`, `spend`, `run_folder`, and `final_glb`.
- **Inspect the run folder.** Open `run_folder` from that JSON. `summary.json` matches the returned stop reason. When `final_glb` is set, that file starts with `glTF`.
- **Proof.** Keep `$EVIDENCE/generate-asset-transcript.json` and copy the returned images the helper saved under `$EVIDENCE`. Copy `summary.json` and the final contact sheet into `$EVIDENCE` as well.

## Gotchas

- The asset server uses the default `runs/` directory. It has no run-root flag. Copy the artifacts into `$EVIDENCE`, and do not delete unrelated run folders.
- A missing API key blocks this journey. A primitive-server export does not verify `generate_asset`.
- The tool returns a list of content items. Read the JSON object at the end, and save the images.
- One request runs at a time inside a single server process. Do not send a second `generate_asset` call on the same session until the first returns.
