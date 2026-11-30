"""Provider fallback per call: Groq -> Gemini -> OpenRouter -> offline rules.

A rate-limited main brain must not poison the whole run — the same question
goes to the next brain. And whatever goes wrong, the feed only ever shows
plain-English notes, never exception class names.
"""

import time

import pytest

from app import llm_factory
from app.llm_factory import MockLLM, llm_text, pop_llm_events


class RateLimitError(Exception):
    """Name mimics the real provider error so _error_kind buckets it right."""


class _Reply:
    def __init__(self, text):
        self.content = text


class _FakeLLM:
    def __init__(self, fn):
        self._fn = fn

    def invoke(self, prompt):
        return self._fn(prompt)


def _raising(exc):
    def fn(prompt):
        raise exc

    return fn


@pytest.fixture
def install_chain(monkeypatch):
    """Install fake providers. Keys: groq / gemini / openrouter -> _FakeLLM."""

    def install(**fakes):
        builders = {
            "groq": ("GROQ_API_KEY", "_groq_llm"),
            "gemini": ("GOOGLE_API_KEY", "_gemini_llm"),
            "openrouter": ("OPENROUTER_API_KEY", "_openrouter_llm"),
        }
        for name, (env_key, builder_name) in builders.items():
            fake = fakes.get(name)
            if fake is None:
                monkeypatch.delenv(env_key, raising=False)
            else:
                monkeypatch.setenv(env_key, f"test-{name}-key")
                monkeypatch.setattr(llm_factory, builder_name, lambda fake=fake: fake)
        llm_factory._reset_provider_cache()
        pop_llm_events()

    yield install
    llm_factory._reset_provider_cache()
    pop_llm_events()


def test_rate_limited_groq_falls_back_to_gemini(install_chain):
    install_chain(
        groq=_FakeLLM(_raising(RateLimitError("429 too many requests"))),
        gemini=_FakeLLM(lambda prompt: _Reply("The backup brain gave the green light to the busiest road.")),
    )
    reply = llm_text("Say something about roads.", agent_style=False)
    assert reply == "The backup brain gave the green light to the busiest road."
    assert reply not in MockLLM.CANNED
    assert pop_llm_events() == [llm_factory.BACKUP_EVENT]


def test_all_providers_fail_plain_rate_limit_event(install_chain):
    install_chain(
        groq=_FakeLLM(_raising(RateLimitError("429 too many requests"))),
        gemini=_FakeLLM(_raising(RateLimitError("rate limit reached"))),
        openrouter=_FakeLLM(_raising(RuntimeError("boom"))),
    )
    reply = llm_text("signal green light prompt", agent_style=False)
    assert reply in MockLLM.CANNED
    # Two failed calls before anyone reads the events -> still ONE plain note,
    # and it must not contain any technical error name.
    llm_text("signal green light prompt", agent_style=False)
    events = pop_llm_events()
    assert events == [llm_factory.RATE_LIMIT_EVENT]
    assert "RateLimitError" not in events[0]
    assert "Error" not in events[0]


def test_timeout_event_is_plain(install_chain):
    def slow(prompt):
        time.sleep(1.5)
        return _Reply("too late")

    install_chain(groq=_FakeLLM(slow))
    reply = llm_text("coordinator prompt", timeout=0.2, agent_style=False)
    assert reply in MockLLM.CANNED
    assert pop_llm_events() == [llm_factory.TIMEOUT_EVENT]


def test_generic_error_event_is_plain(install_chain):
    install_chain(groq=_FakeLLM(_raising(ValueError("something weird"))))
    reply = llm_text("vehicle prompt", agent_style=False)
    assert reply in MockLLM.CANNED
    events = pop_llm_events()
    assert events == [llm_factory.ERROR_EVENT]
    assert "ValueError" not in events[0]
