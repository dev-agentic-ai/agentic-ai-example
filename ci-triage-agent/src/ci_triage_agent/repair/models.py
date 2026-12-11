"""The Repair Agent's chat model: REPAIR_MODEL with the five repair tools bound.

Unlike the triage nodes (one structured answer each), the agent works in
turns of tool calls. ``tool_choice="any"`` makes every turn a tool call, so
the model can't end an attempt with prose: it has to call Submit (and if it
somehow doesn't, the loop judges whatever patch is there).

Built lazily and cached, like ``agent/models.py``, so importing never needs
an API key. The provider is a setting ("provider:model"), so comparing
OpenAI and Gemini is a config change.
"""

from functools import lru_cache

from ci_triage_agent.agent.models import LLM_ATTEMPTS, chat_model
from ci_triage_agent.config import get_settings
from ci_triage_agent.repair.schema import TOOL_ARG_MODELS


@lru_cache
def repair_llm():
    llm = chat_model(get_settings().repair_model)
    return llm.bind_tools(list(TOOL_ARG_MODELS), tool_choice="any").with_retry(stop_after_attempt=LLM_ATTEMPTS)
