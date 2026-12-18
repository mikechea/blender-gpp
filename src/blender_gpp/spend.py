"""Token-based spend calculation from model responses and a price table.

Spend is computed locally from each AIMessage's usage_metadata so budget
enforcement does not depend on tracing. Unknown models and responses without
usage metadata contribute $0.00.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage

TOKENS_PER_MILLION = 1_000_000


@dataclass(frozen=True)
class ModelPrice:
    """USD per million input and output tokens."""

    input_per_million: float
    output_per_million: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_per_million + output_tokens * self.output_per_million) / TOKENS_PER_MILLION


PriceTable = Mapping[str, ModelPrice]

DEFAULT_PRICE_TABLE: dict[str, ModelPrice] = {
    "claude-sonnet-5-5": ModelPrice(input_per_million=3.0, output_per_million=15.0),
}


def default_price_table() -> dict[str, ModelPrice]:
    return dict(DEFAULT_PRICE_TABLE)


def response_cost(model: BaseChatModel, message: BaseMessage, prices: PriceTable) -> float:
    """Return the USD cost of one model response, or 0.0 if usage or price is missing."""
    if not isinstance(message, AIMessage) or not message.usage_metadata:
        return 0.0
    price = _lookup_price(model, message, prices)
    if price is None:
        return 0.0
    return price.cost(
        message.usage_metadata.get("input_tokens", 0),
        message.usage_metadata.get("output_tokens", 0),
    )


def _lookup_price(model: BaseChatModel, message: AIMessage, prices: PriceTable) -> ModelPrice | None:
    metadata = message.response_metadata or {}
    candidates = (
        metadata.get("model_name"),
        metadata.get("model"),
        getattr(model, "model_name", None),
        getattr(model, "model", None),
        model._llm_type,
    )
    for name in candidates:
        if not isinstance(name, str) or not name:
            continue
        if name in prices:
            return prices[name]
        if ":" in name:
            bare = name.split(":", 1)[1]
            if bare in prices:
                return prices[bare]
    return None


class SpendTracker:
    """Accumulates USD spend across every recorded model response."""

    def __init__(self, prices: PriceTable) -> None:
        self._prices = prices
        self.total = 0.0

    def recorder(self, model: BaseChatModel) -> Callable[[BaseMessage], None]:
        def record(message: BaseMessage) -> None:
            self.total += response_cost(model, message, self._prices)

        return record
