# Build a part

Build a part lets an MCP client add a named primitive, see it in the scene, and get a named error when the same part name is used again.

## Sub-features

- `build-add` adds a cube with an absolute size and a bottom-center location.
- `build-list` returns that part from `list_scene`.
- `build-duplicate-name` rejects a second part with the same name and names the existing part in the hint.

## How to get to it (user POV)

- Connect an MCP client to `uv run blender-gpp-server` and call `add_primitive`, then `list_scene`.
- Ask the client to build a named part, as in the README example "build a low-poly lighthouse".

## Driving it with drive_mcp

Preconditions:

- Doctor reports `"ok": true`.
- `WORK` and `EVIDENCE` exist for this `RUN_ID`.
- No server from an earlier feature is still being driven.

- **Add the part.** Start a primitive session and add `box`. Run the session helper with `{"tool":"add_primitive","arguments":{"kind":"cube","name":"box","size":[1,1,1],"location":[0,0,0]}}`. The result JSON has `"name": "box"`, `"size": [1.0, 1.0, 1.0]`, and `"bounds_min"` z of `0.0`.
- **Read the scene.** Call `list_scene` in the same session. The result has `"count": 1` and one part named `box`.
- **Reject a duplicate.** Call `add_primitive` again with `"name": "box"`. The result contains `"error"` mentioning that `box` already exists, and the hint lists `box`.
- **Confirm the scene did not grow.** Call `list_scene` again. `"count"` is still `1`.
- **Proof.** Save the transcript to `$EVIDENCE/build-part-transcript.json`. It shows the add result, the first `list_scene`, the duplicate error, and the unchanged count.

## Gotchas

- `location` is the bottom-center. A cube of height 1 at z 0 has `bounds_min` z 0 and `bounds_max` z 1.
- A duplicate name is a tool result with `error` and `hint`. It is not an MCP protocol error.
- Each session starts empty. A `list_scene` from a new session will not show `box` from the previous session.
