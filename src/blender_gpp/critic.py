from __future__ import annotations

import base64
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from blender_gpp import prompts
from blender_gpp.spec import Spec

MAX_ISSUES = 3


class RubricScores(BaseModel):
    parts_present: float = Field(ge=0, le=10, description="All parts from the spec are present")
    proportions: float = Field(ge=0, le=10, description="Sizes and ratios match the spec")
    silhouette: float = Field(ge=0, le=10, description="Overall shape and part contact read clearly")
    colors: float = Field(ge=0, le=10, description="Flat colors match the spec")


class Issue(BaseModel):
    part: str = Field(description="Exact name of the part with the problem")
    problem: str = Field(description="What is wrong with the part")
    suggested_fix: str = Field(description="Concrete change the builder can make with primitive tools")


class Critique(BaseModel):
    """The critic's rubric score and part-level issues for one iteration."""

    rubric: RubricScores
    score: float = Field(ge=0, le=10, description="Overall score from 0 to 10")
    issues: list[Issue] = Field(default_factory=list, description="Highest-impact issues first")


class CriticFailed(Exception):
    """The critic did not return a valid critique."""


async def critique(
    model: BaseChatModel,
    spec: Spec,
    scene_graph: dict[str, Any],
    contact_sheet: Path,
    on_response: Callable[[BaseMessage], None] | None = None,
) -> Critique:
    """Score the rendered contact sheet against the spec and scene graph."""
    image_b64 = base64.b64encode(contact_sheet.read_bytes()).decode("ascii")
    summary = f"Spec:\n{spec.model_dump_json(indent=2)}\n\nScene graph:\n{json.dumps(scene_graph, indent=2)}"
    messages = [
        SystemMessage(prompts.CRITIC),
        HumanMessage(
            content=[
                {"type": "text", "text": summary},
                {"type": "image", "base64": image_b64, "mime_type": "image/png"},
            ]
        ),
    ]
    structured = model.with_structured_output(Critique, include_raw=True, method="json_schema")
    output = cast(dict[str, Any], await structured.ainvoke(messages))
    if on_response is not None and isinstance(output.get("raw"), BaseMessage):
        on_response(output["raw"])
    if not isinstance(output["parsed"], Critique):
        error = output["parsing_error"]
        raise CriticFailed(str(error) if error else "no critique was returned")
    parsed = output["parsed"]
    return parsed.model_copy(update={"issues": parsed.issues[:MAX_ISSUES]})
