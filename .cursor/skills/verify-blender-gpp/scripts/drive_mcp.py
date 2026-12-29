#!/usr/bin/env python3
"""Drive the blender-gpp MCP servers over stdio for verification."""

from __future__ import annotations

import argparse
import asyncio
import base64
import ctypes
import ctypes.util
import json
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

PRIMITIVE_TOOLS = [
    "add_modifier",
    "add_primitive",
    "delete",
    "duplicate",
    "export_glb",
    "list_scene",
    "load_blend",
    "render_views",
    "reset_scene",
    "save_blend",
    "set_material",
    "transform",
]


def server_params(kind: str) -> StdioServerParameters:
    module = "blender_gpp.server" if kind == "primitive" else "blender_gpp.asset_server"
    return StdioServerParameters(command=sys.executable, args=["-m", module])


def egl_available() -> bool:
    name = ctypes.util.find_library("EGL")
    if not name:
        return False
    try:
        ctypes.CDLL(name)
    except OSError:
        return False
    return True


def content_record(content: object, evidence: Path | None, stem: str) -> dict:
    kind = getattr(content, "type", None)
    if kind == "text":
        text = getattr(content, "text", "")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = text
        return {"type": "text", "value": parsed}
    if kind == "image":
        data = getattr(content, "data", "")
        mime = getattr(content, "mime_type", None) or getattr(content, "mimeType", None)
        saved = None
        if evidence is not None and data:
            evidence.mkdir(parents=True, exist_ok=True)
            saved_path = evidence / f"{stem}.png"
            saved_path.write_bytes(base64.b64decode(data))
            saved = str(saved_path)
        return {"type": "image", "mime_type": mime, "bytes": len(data or ""), "saved": saved}
    return {"type": kind, "repr": repr(content)}


async def run_session(kind: str, log_path: Path, transcript_path: Path, evidence: Path | None) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    transcript_path.parent.mkdir(parents=True, exist_ok=True)
    steps = [json.loads(line) for line in sys.stdin if line.strip()]
    records = []
    with log_path.open("w") as log:
        async with Client(stdio_client(server_params(kind), errlog=log)) as client:
            for index, step in enumerate(steps, start=1):
                tool = step["tool"]
                arguments = step.get("arguments") or {}
                result = await client.call_tool(tool, arguments)
                record = {
                    "step": index,
                    "tool": tool,
                    "arguments": arguments,
                    "is_error": result.is_error,
                    "content": [
                        content_record(item, evidence, f"{index:02d}-{tool}")
                        for item in result.content
                    ],
                }
                records.append(record)
                print(json.dumps(record))
                if result.is_error:
                    transcript_path.write_text(json.dumps(records, indent=2) + "\n")
                    return 1
    transcript_path.write_text(json.dumps(records, indent=2) + "\n")
    return 0


async def doctor(log_path: Path) -> int:
    report: dict = {
        "python": sys.version.split()[0],
        "egl": egl_available(),
        "executable": sys.executable,
    }
    try:
        import bpy

        report["bpy"] = bpy.app.version_string
    except Exception as exc:  # noqa: BLE001 - doctor reports the import failure
        report["bpy_error"] = f"{type(exc).__name__}: {exc}"
        print(json.dumps(report))
        return 1

    log_path.parent.mkdir(parents=True, exist_ok=True)
    probe = Path("/tmp/blender-gpp-doctor-sheet.png")
    try:
        with log_path.open("w") as log:
            async with Client(stdio_client(server_params("primitive"), errlog=log)) as client:
                listed = await client.list_tools()
                names = sorted(tool.name for tool in listed.tools)
                report["tools"] = names
                added = await client.call_tool(
                    "add_primitive",
                    {"kind": "cube", "name": "doctor_box", "size": [1, 1, 1]},
                )
                rendered = await client.call_tool(
                    "render_views",
                    {"resolution": 256, "save_path": str(probe)},
                )
                report["add_error"] = added.is_error
                report["render_error"] = rendered.is_error
                report["render_types"] = [item.type for item in rendered.content]
                report["render_file"] = probe.is_file() and probe.stat().st_size > 0
    except Exception as exc:  # noqa: BLE001 - doctor reports a dead server
        report["server_error"] = f"{type(exc).__name__}: {exc}"
        report["server_log"] = log_path.read_text()[-1000:] if log_path.is_file() else ""
        print(json.dumps(report))
        return 1

    ok = (
        report.get("tools") == PRIMITIVE_TOOLS
        and report.get("add_error") is False
        and report.get("render_error") is False
        and report.get("render_file") is True
        and "exec_python" not in report.get("tools", [])
    )
    report["ok"] = ok
    report["server_log"] = str(log_path)
    print(json.dumps(report))
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    doctor_parser = sub.add_parser("doctor", help="read-only readiness check")
    doctor_parser.add_argument("--log", type=Path, default=Path("/tmp/blender-gpp-doctor.log"))

    session_parser = sub.add_parser("session", help="run JSON tool calls from stdin")
    session_parser.add_argument("--server", choices=("primitive", "asset"), default="primitive")
    session_parser.add_argument("--log", type=Path, required=True)
    session_parser.add_argument("--transcript", type=Path, required=True)
    session_parser.add_argument("--evidence", type=Path)

    args = parser.parse_args()
    if args.command == "doctor":
        return asyncio.run(doctor(args.log))
    return asyncio.run(run_session(args.server, args.log, args.transcript, args.evidence))


if __name__ == "__main__":
    sys.exit(main())
