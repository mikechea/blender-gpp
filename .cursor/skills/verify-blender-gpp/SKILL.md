---
name: verify-blender-gpp
description: Drive blender-gpp the way a user does, through the primitive MCP server, the blender-gpp CLI, or generate_asset, and capture scene, render, and export evidence. Use when a change needs proof beyond pytest.
---

# Verify blender-gpp

This skill drives the real app. The primary surface is the primitive Blender MCP server (`uv run blender-gpp-server`). The same build is also reached from the `blender-gpp` CLI and from the asset-request server (`generate_asset`). Pytest is a developer check, and it is not a substitute for these user paths.

Read [features/README.md](features/README.md) before driving. Use the matching feature file as the recipe.

## Launch

There is no long-lived HTTP server. Each drive starts its own stdio MCP process, and that process owns its Blender scene.

From the repo root:

```bash
export PATH="$HOME/.local/bin:$PATH"
uv sync
```

Ready means `uv run python .cursor/skills/verify-blender-gpp/scripts/drive_mcp.py doctor` prints JSON with `"ok": true`. That check imports `bpy`, starts `blender_gpp.server`, lists the primitive tools, adds a cube, and renders a contact sheet.

If doctor fails on render and the server log says `Couldn't open libEGL.so.1`, install the library and rerun doctor:

```bash
sudo apt-get install -y libegl1
```

The CLI and `generate_asset` also need `ANTHROPIC_API_KEY` in the environment or in a git-ignored `.env`. Without that key, drive the primitive server and report the CLI and `generate_asset` paths as blocked. Do not treat a missing key as a product failure.

Teardown is automatic: the helper closes the stdio client, and the server process exits with it. Do not leave a session helper running.

## Doctor

```bash
uv run python .cursor/skills/verify-blender-gpp/scripts/drive_mcp.py doctor
```

Require `"ok": true`, `"bpy": "5.3.1"` or the version pinned by `uv.lock`, and the twelve primitive tool names with no `exec_python`. The doctor starts and stops its own server. It does not attach to a server someone else started.

## Drive

The helper is executable. Invoke it with `uv run python` as shown. It speaks MCP to a server this run starts.

Primitive session. Stdin is one JSON object per line, `{"tool": "<name>", "arguments": { ... }}`:

```bash
RUN_ID=$(date +%Y%m%d-%H%M%S)
EVIDENCE=/tmp/blender-gpp-verify/evidence/$RUN_ID
WORK=/tmp/blender-gpp-verify/work/$RUN_ID
mkdir -p "$EVIDENCE" "$WORK"
uv run python .cursor/skills/verify-blender-gpp/scripts/drive_mcp.py session \
  --server primitive \
  --log "$WORK/server.log" \
  --transcript "$EVIDENCE/transcript.json" \
  --evidence "$EVIDENCE" <<'EOF'
{"tool":"add_primitive","arguments":{"kind":"cube","name":"box","size":[1,1,1]}}
{"tool":"list_scene","arguments":{}}
EOF
```

Asset-request session, only when `ANTHROPIC_API_KEY` is set:

```bash
uv run python .cursor/skills/verify-blender-gpp/scripts/drive_mcp.py session \
  --server asset \
  --log "$WORK/asset-server.log" \
  --transcript "$EVIDENCE/asset-transcript.json" \
  --evidence "$EVIDENCE" <<'EOF'
{"tool":"generate_asset","arguments":{"prompt":"a low-poly cube"}}
EOF
```

CLI, only when `ANTHROPIC_API_KEY` is set. Give the run its own folder:

```bash
uv run blender-gpp "a low-poly cube" --run-root "$WORK/runs" --max-iterations 1
```

Stable handles are tool names and part names. A tool error comes back as a JSON object with `error` and `hint` inside a successful MCP result. `is_error: true` means the call itself failed.

Two primitive servers can run side by side, because each process has its own scene. Give each run its own `WORK` and `EVIDENCE` directories so export paths and transcripts do not collide. Never drive a server this verification run did not start.

## Evidence

Proof lives in `/tmp/blender-gpp-verify/evidence/$RUN_ID/`. Cleanup must leave that directory in place.

Capture:

- the helper transcript, including each tool name, arguments, and result
- `list_scene` JSON after a mutation, as the second view of the stored scene
- the contact sheet PNG, either the file passed as `save_path` or the image the helper writes under the evidence directory
- the exported `.glb`, whose first four bytes are `glTF`
- for the CLI or `generate_asset`, the run folder: `summary.json`, `asset.glb`, and the contact sheets

Exercise the user path. Call MCP tools or the CLI. Do not prove a user journey by calling `blender_gpp.scene` directly.

## Cleanup

Remove only the work directory for this run:

```bash
rm -rf "$WORK"
```

Do not delete `/tmp/blender-gpp-verify/evidence/$RUN_ID/`. Do not kill processes by name. The session helper already stops the server it started. If a helper is still running, stop that PID only.

## Helpers

`scripts/drive_mcp.py` is the only helper. `doctor` checks readiness. `session` runs the JSON lines from stdin against `primitive` or `asset` and writes the transcript.
