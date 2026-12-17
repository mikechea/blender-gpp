from __future__ import annotations

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from blender_gpp import prompts
from blender_gpp.spec import Spec


class PlannerFailed(Exception):
    """The planner returned an invalid spec on every attempt."""


async def plan(model: BaseChatModel, prompt: str, attempts: int = 2) -> Spec:
    """Ask for a spec, feeding the rejection reason back on each retry."""
    # Forced tool calling is unsupported on newer Claude models, so ask for native JSON-schema output.
    structured = model.with_structured_output(Spec, include_raw=True, method="json_schema")
    messages: list[BaseMessage] = [SystemMessage(prompts.PLANNER), HumanMessage(prompt)]
    reason = ""
    for _ in range(attempts):
        output = await structured.ainvoke(messages)
        assert isinstance(output, dict)
        if isinstance(output["parsed"], Spec):
            return output["parsed"]
        error = output["parsing_error"]
        reason = str(error) if error else "no spec was returned"
        messages = [*messages[:2], HumanMessage(f"Your previous spec was rejected:\n{reason}\nReturn a corrected spec.")]
    raise PlannerFailed(reason)
