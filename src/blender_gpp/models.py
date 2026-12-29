"""Role models from "provider:model" strings, e.g. "xai:grok-4.7".

Any provider init_chat_model supports works once its LangChain package is
installed, e.g. "anthropic:..." with langchain-anthropic or "bedrock_converse:..."
with langchain-aws. API keys come from the environment.
"""

from __future__ import annotations

import os

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel

from blender_gpp.asset_request import RoleModels

DEFAULT_MODEL = "xai:grok-4.7"
GROK_API_BASE = "https://api.grok.com/v1"


def load_role_models(planner: str, builder: str, critic: str) -> RoleModels:
    return RoleModels(
        planner=_load_chat_model(planner),
        builder=_load_chat_model(builder),
        critic=_load_chat_model(critic),
    )


def _load_chat_model(name: str) -> BaseChatModel:
    if not _is_grok_model(name):
        return init_chat_model(name)
    # langchain-xai still defaults to api.x.ai; the current Grok API host is api.grok.com.
    base_url = os.environ.get("XAI_API_BASE") or GROK_API_BASE
    grok_key = os.environ.get("GROK_API_KEY")
    if not os.environ.get("XAI_API_KEY") and grok_key:
        return init_chat_model(name, api_key=grok_key, base_url=base_url)
    return init_chat_model(name, base_url=base_url)


def _is_grok_model(name: str) -> bool:
    provider, _, bare = name.partition(":")
    if bare:
        return provider == "xai" or bare.startswith("grok")
    return name.startswith("grok")
