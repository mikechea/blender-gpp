"""Role models from "provider:model" strings, e.g. "anthropic:claude-sonnet-5-5".

Any provider init_chat_model supports works once its LangChain package is
installed, e.g. "bedrock_converse:..." with langchain-aws or "deepseek:..."
with langchain-deepseek. API keys come from the environment.
"""

from __future__ import annotations

from langchain.chat_models import init_chat_model

from blender_gpp.asset_request import RoleModels

DEFAULT_MODEL = "anthropic:claude-sonnet-5-5"


def load_role_models(planner: str, builder: str, critic: str) -> RoleModels:
    return RoleModels(
        planner=init_chat_model(planner),
        builder=init_chat_model(builder),
        critic=init_chat_model(critic),
    )
