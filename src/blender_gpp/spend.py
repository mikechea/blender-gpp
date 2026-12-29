"""Token-usage spend tracking against a configurable price table."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage


@dataclass(frozen=True)
class ModelPrice:
    """Model pricing in USD per million tokens."""

    input_per_million: float
    output_per_million: float

    def __post_init__(self) -> None:
        if self.input_per_million < 0 or self.output_per_million < 0:
            raise ValueError(
                f"model prices must be non-negative, got input={self.input_per_million}, output={self.output_per_million}"
            )


DEFAULT_PRICES: dict[str, ModelPrice] = {
    "grok-4.7": ModelPrice(2.0, 6.0),
    "grok-4.6": ModelPrice(2.0, 6.0),
    "grok-4.5": ModelPrice(2.0, 6.0),
    "grok-4.3": ModelPrice(1.25, 2.50),
    "claude-sonnet-5-5": ModelPrice(3.0, 15.0),
    "claude-sonnet-4-5": ModelPrice(3.0, 15.0),
    "claude-sonnet-4-0": ModelPrice(3.0, 15.0),
    "claude-haiku-4-5": ModelPrice(1.0, 5.0),
    "claude-opus-4-5": ModelPrice(5.0, 25.0),
}


def model_name(model: BaseChatModel) -> str:
    """Best-effort model identifier across LangChain chat model wrappers."""
    for attr in ("model_name", "model", "model_id"):
        value = getattr(model, attr, None)
        if isinstance(value, str) and value:
            return value
    return model._llm_type


def lookup_price(name: str, prices: Mapping[str, ModelPrice]) -> ModelPrice | None:
    """Find a model's price by exact name, tolerating optional provider prefixes."""
    if name in prices:
        return prices[name]
    bare = name.split(":", 1)[1] if ":" in name else name
    if bare in prices:
        return prices[bare]
    for key, price in prices.items():
        if ":" in key and key.split(":", 1)[1] == bare:
            return price
    return None


def message_cost(message: AIMessage, price: ModelPrice | None) -> float:
    """Compute USD cost for one model response from its LangChain usage_metadata."""
    if price is None or not message.usage_metadata:
        return 0.0
    usage = message.usage_metadata
    return (
        usage.get("input_tokens", 0) * price.input_per_million
        + usage.get("output_tokens", 0) * price.output_per_million
    ) / 1_000_000
