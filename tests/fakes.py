from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field


class ScriptedChatModel(BaseChatModel):
    """Replays scripted AIMessages and records what each call was given.

    Supports bind_tools. with_structured_output is LangChain's default, which
    ignores `method` and reads the structured output from a tool call, so
    script it with spec_message or critique_message.
    """

    script: list[AIMessage]
    model_name: str | None = None
    calls: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        return self.bind(tools=[convert_to_openai_tool(t) for t in tools], **kwargs)

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        offered = {t["function"]["name"] for t in kwargs.get("tools", [])}
        self.calls.append({"messages": list(messages), "tools": offered})
        if len(self.calls) > len(self.script):
            raise AssertionError(f"script exhausted after {len(self.script)} responses")
        return ChatResult(generations=[ChatGeneration(message=self.script[len(self.calls) - 1])])


def tool_calls(*calls: tuple[str, dict]) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": f"call_{i}"} for i, (name, args) in enumerate(calls)],
    )


def spec_message(parts: list[dict]) -> AIMessage:
    return tool_calls(("Spec", {"parts": parts}))


def part(name: str, kind: str = "cube", size=(1.0, 1.0, 1.0), color: str = "#888888", relation: str = "on the ground") -> dict:
    return {"name": name, "kind": kind, "size": list(size), "color": color, "relation": relation}


def issue(part_name: str, problem: str = "misaligned", suggested_fix: str = "move it") -> dict:
    return {"part": part_name, "problem": problem, "suggested_fix": suggested_fix}


def critique_message(score: float = 8.0, issues: list[dict] | None = None, rubric: dict | None = None) -> AIMessage:
    scores = rubric or {"parts_present": score, "proportions": score, "silhouette": score, "colors": score}
    return tool_calls(("Critique", {"rubric": scores, "score": score, "issues": issues or []}))


def with_usage(message: AIMessage, input_tokens: int, output_tokens: int) -> AIMessage:
    return message.model_copy(
        update={
            "usage_metadata": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": input_tokens + output_tokens,
            }
        }
    )
