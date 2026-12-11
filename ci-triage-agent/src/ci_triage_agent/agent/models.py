"""LLM factories, one per LLM node.

Models are built lazily (and cached) so importing the graph never needs API
keys. Each node's model is configured as "provider:model" in settings, which
makes per-node provider and tier comparisons a config change, not a code change.
"""

from functools import lru_cache
from typing import Any

from langchain.chat_models import init_chat_model
from pydantic import BaseModel

from ci_triage_agent.agent.schema_type import Correlation, FixProposal, LogAnalysis
from ci_triage_agent.config import get_settings

LLM_ATTEMPTS = 3  # covers transient API errors and structured-output validation failures


def _credentials(provider: str) -> dict[str, Any]:
    """Pass keys from settings explicitly, so a .env file is enough."""
    settings = get_settings()
    if provider == "openai" and settings.openai_api_key:
        return {"api_key": settings.openai_api_key}
    if provider in {"google_genai", "google-genai"} and settings.gemini_api_key:
        return {"google_api_key": settings.gemini_api_key}
    if provider == "anthropic" and settings.anthropic_api_key:
        return {"api_key": settings.anthropic_api_key}
    return {}


def chat_model(spec: str):
    """A plain chat model from a "provider:model" spec, with its key from settings.

    Shared by the triage nodes (structured output) and the Repair Agent
    (tool calling), so provider and key handling live in one place.
    """
    provider, sep, name = spec.partition(":")
    if not sep:  # bare model name -> assume OpenAI
        provider, name = "openai", spec
    return init_chat_model(name, model_provider=provider, **_credentials(provider))


def _build(spec: str, schema: type[BaseModel]):
    return chat_model(spec).with_structured_output(schema).with_retry(stop_after_attempt=LLM_ATTEMPTS)


@lru_cache
def analyze_llm():
    return _build(get_settings().analyze_model, LogAnalysis)


@lru_cache
def correlate_llm():
    return _build(get_settings().correlate_model, Correlation)


@lru_cache
def fix_llm():
    return _build(get_settings().fix_model, FixProposal)
