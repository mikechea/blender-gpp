# Render and export

Render and export lets an MCP client capture the four-view contact sheet and write the scene to a `.glb` file.

## Sub-features

- `render-sheet` writes a labeled contact sheet after a part exists.
- `render-empty` rejects a render of an empty scene.
- `export-glb` writes a `.glb` of the current scene.
- `export-empty` rejects an export of an empty scene.

## How to get to it (user POV)

- Connect an MCP client to `uv run blender-gpp-server` and call `render_views` or `export_glb`.
- Ask the client to render the views or export the asset, as in the README.

## Driving it with drive_mcp

Preconditions:

- Doctor reports `"ok": true`, including a successful render probe.
- `WORK` and `EVIDENCE` exist for this `RUN_ID`.

- **Empty render fails.** In a fresh primitive session, call `render_views` with `{"resolution":256,"save_path":"$WORK/empty.png"}`. The result contains `"error": "scene is empty"`.
- **Add a part.** Call `add_primitive` with `{"kind":"cube","name":"box","size":[1,1,1]}`. The result names `box`.
- **Render.** Call `render_views` with `{"resolution":256,"save_path":"$WORK/contact_sheet.png"}`. The MCP result contains an image, and `$WORK/contact_sheet.png` is a PNG. The helper also writes the image under `$EVIDENCE`.
- **Export.** Call `export_glb` with `{"path":"$WORK/box.glb"}`. The result contains that path and a byte count. The file starts with `glTF`.
- **Read back the scene.** Call `list_scene`. The only part is `box`.
- **Proof.** Copy `$WORK/contact_sheet.png` and `$WORK/box.glb` into `$EVIDENCE` before cleanup, and keep `$EVIDENCE/render-export-transcript.json`.

## Gotchas

- `render_views` needs `libEGL`. If the server exits during render, rerun doctor and read the server log.
- Resolution must be from 256 to 2048. The journey uses 256.
- The export path must end in `.glb`.
- `render_views` returns an image. Do not expect a JSON object on success.
- Copy proof files out of `$WORK` before deleting `$WORK`.
