"""Tests for repair/models.py and the shared chat_model() in agent/models.py (no API calls)."""

import pytest

from ci_triage_agent.agent import models as agent_models
from ci_triage_agent.repair import models as repair_models


class FakeChat:
    """Records how the model was built and configured."""

    def __init__(self, name, model_provider, **kwargs):
        self.name, self.provider, self.kwargs = name, model_provider, kwargs
        self.bound = None
        self.retry = None

    def bind_tools(self, tools, tool_choice=None):
        self.bound = ([t.__name__ for t in tools], tool_choice)
        return self

    def with_structured_output(self, schema):
        self.structured = schema
        return self

    def with_retry(self, stop_after_attempt):
        self.retry = stop_after_attempt
        return self


@pytest.fixture
def fake_init(monkeypatch):
    built = []

    def init(name, model_provider, **kwargs):
        built.append(FakeChat(name, model_provider, **kwargs))
        return built[-1]

    monkeypatch.setattr(agent_models, "init_chat_model", init)
    repair_models.repair_llm.cache_clear()
    yield built
    repair_models.repair_llm.cache_clear()


def test_repair_llm_binds_the_five_tools_and_forces_a_tool_call(fake_init, monkeypatch):
    monkeypatch.setenv("REPAIR_MODEL", "google_genai:some-model")
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    llm = repair_models.repair_llm()
    assert (llm.name, llm.provider, llm.kwargs) == ("some-model", "google_genai", {"google_api_key": "g-key"})
    assert llm.bound == (["ListFiles", "ReadFile", "SearchRepo", "EditFile", "Submit"], "any")
    assert llm.retry == agent_models.LLM_ATTEMPTS


def test_repair_llm_is_cached(fake_init):
    assert repair_models.repair_llm() is repair_models.repair_llm()
    assert len(fake_init) == 1


def test_tool_names_match_what_the_nodes_dispatch():
    from ci_triage_agent.repair.nodes import SUBMIT
    from ci_triage_agent.repair.schema import TOOL_ARG_MODELS
    from ci_triage_agent.repair.workspace import HANDLERS
    assert {m.__name__ for m in TOOL_ARG_MODELS} == set(HANDLERS) | {SUBMIT}


@pytest.mark.parametrize("spec, expected", [
    ("openai:gpt-x", ("gpt-x", "openai")),
    ("gpt-x", ("gpt-x", "openai")),                      # bare name -> OpenAI, as before
    ("anthropic:claude-x", ("claude-x", "anthropic")),
])
def test_chat_model_parses_provider_specs(fake_init, spec, expected):
    llm = agent_models.chat_model(spec)
    assert (llm.name, llm.provider) == expected


def test_triage_models_still_use_structured_output(fake_init):
    from ci_triage_agent.agent.schema_type import LogAnalysis
    agent_models.analyze_llm.cache_clear()
    llm = agent_models.analyze_llm()
    assert llm.structured is LogAnalysis and llm.retry == agent_models.LLM_ATTEMPTS
    agent_models.analyze_llm.cache_clear()
