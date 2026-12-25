from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any


def slugify(prompt: str, max_length: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", prompt.lower()).strip("-")
    return slug[:max_length].rstrip("-") or "asset"


class RunFolder:
    """runs/<timestamp>-<slug>/ holding everything one asset request recorded."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def create(cls, root: Path, prompt: str) -> RunFolder:
        stem = f"{datetime.now():%Y%m%d-%H%M%S}-{slugify(prompt)}"
        path, n = root / stem, 1
        while path.exists():
            n += 1
            path = root / f"{stem}-{n}"
        path.mkdir(parents=True)
        return cls(path)

    @property
    def spec(self) -> Path:
        return self.path / "spec.json"

    @property
    def asset(self) -> Path:
        return self.path / "asset.glb"

    @property
    def first_glb(self) -> Path:
        return self.path / "first.glb"

    @property
    def final_glb(self) -> Path:
        return self.path / "final.glb"

    @property
    def first_views(self) -> Path:
        return self.path / "first_views.png"

    @property
    def final_views(self) -> Path:
        return self.path / "final_views.png"

    @property
    def summary(self) -> Path:
        return self.path / "summary.json"

    @property
    def server_log(self) -> Path:
        return self.path / "server.log"

    def iteration(self, number: int) -> Path:
        path = self.path / f"iteration-{number}"
        path.mkdir(exist_ok=True)
        return path

    def tool_calls(self, iteration: int) -> Path:
        return self.iteration(iteration) / "tool_calls.json"

    def scene(self, iteration: int) -> Path:
        return self.iteration(iteration) / "scene.blend"

    def contact_sheet(self, iteration: int) -> Path:
        return self.iteration(iteration) / "contact_sheet.png"

    def scene_graph(self, iteration: int) -> Path:
        return self.iteration(iteration) / "scene.json"

    def critique(self, iteration: int) -> Path:
        return self.iteration(iteration) / "critique.json"

    @staticmethod
    def write_json(path: Path, data: Any) -> None:
        path.write_text(json.dumps(data, indent=2) + "\n")
