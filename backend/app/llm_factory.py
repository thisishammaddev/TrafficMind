import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

# Hard cap on any single coordination round of LLM calls. A slow or busy free
# provider must never stall a simulation tick: providers are tried in the
# user's order (Groq -> Gemini -> OpenRouter) inside this one budget, and if
# every provider fails we fall back to the simple rule-based message.
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "20"))
_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="llm-call")
_events = []  # human-readable LLM fallback events, drained by the coordination layer
_events_lock = threading.Lock()

log = logging.getLogger("trafficmind.llm")

# Plain-English feed lines for every failure kind. NEVER put exception class
# names or technical words in these — people reading the dashboard are not
# programmers. The real exception goes to the server log instead.
RATE_LIMIT_EVENT = (
    "The AI brain is getting too many questions right now, so the simple rules did this job. "
    "The AI will try again on the next team talk."
)
TIMEOUT_EVENT = "The AI brain was too slow to answer, so the simple rules did this job."
ERROR_EVENT = "The AI brain could not answer, so the simple rules did this job."
BACKUP_EVENT = "The main AI brain was busy, so the backup brain answered."


def _record_event(msg):
    # Several agents call the brain in parallel; if they all hit the same
    # problem, the feed should show the note once, not five times.
    with _events_lock:
        if msg not in _events:
            _events.append(msg)


def pop_llm_events():
    """Return (and clear) LLM fallback events since the last call."""
    with _events_lock:
        ev = list(_events)
        _events.clear()
    return ev


class MockLLM:
    """Deterministic offline 'brain'. Answers from simple rules, no internet.

    Used when no free API key is set, and as the instant fallback when every
    real provider fails. All lines are super simple everyday English.
    """

    name = "mock-rule-based"

    # Every canned line this class can produce. The chatbot uses this list to
    # guarantee a canned agent line never leaks out as a chat answer.
    CANNED = [
        "I look at all the roads and make one plan so the cars keep moving.",
        "I give the green light to the road with the most cars waiting, and I keep it fair for the other roads.",
        "Most cars stay on their road, but some cars move to a less busy road when their road is full.",
        "An ambulance or fire truck always goes first. I ask for a green light on its road until it passes.",
        "I watch the waiting times and the long lines of cars, and I tell the team if one road is stuck for too long.",
        "I help the signal, vehicle and emergency teams work together on this step.",
    ]

    def invoke(self, prompt):
        p = str(prompt).lower()
        if "coordinat" in p:
            msg = self.CANNED[0]
        elif "signal" in p or "green light" in p:
            msg = self.CANNED[1]
        elif "vehicle" in p or "route" in p:
            msg = self.CANNED[2]
        elif "emergency" in p or "ambulance" in p:
            msg = self.CANNED[3]
        elif "monitor" in p or "watch" in p:
            msg = self.CANNED[4]
        else:
            msg = self.CANNED[5]

        class R:
            pass

        r = R()
        r.content = msg
        return r


# -- provider chain ---------------------------------------------------------
# One builder per provider, in the user's chosen order. llm_text walks this
# chain per call, so a rate-limited Groq no longer poisons the whole run —
# the same question is asked to Gemini, then OpenRouter, before giving up.


def _groq_llm():
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        api_key=os.getenv("GROQ_API_KEY"),
        base_url="https://api.groq.com/openai/v1",
        temperature=0.2,
    )


def _gemini_llm():
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
        google_api_key=os.getenv("GOOGLE_API_KEY"),
        temperature=0.2,
    )


def _openrouter_llm():
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=os.getenv("OPENROUTER_MODEL", "openrouter/free"),
        api_key=os.getenv("OPENROUTER_API_KEY"),
        base_url="https://openrouter.ai/api/v1",
        temperature=0.2,
    )


# Builder names (not function objects) so the chain always uses the current
# module-level builders — tests can swap in fakes by name.
_PROVIDER_DEFS = [
    ("groq", "GROQ_API_KEY", "_groq_llm"),
    ("google-gemini", "GOOGLE_API_KEY", "_gemini_llm"),
    ("openrouter", "OPENROUTER_API_KEY", "_openrouter_llm"),
]

_chain_cache = None


def _provider_chain():
    """[(name, llm), ...] for every provider with a key set, in order."""
    global _chain_cache
    if _chain_cache is not None:
        return _chain_cache
    chain = []
    for name, env_key, builder_name in _PROVIDER_DEFS:
        if os.getenv(env_key):
            try:
                chain.append((name, globals()[builder_name]()))
            except Exception:
                log.exception("Could not set up the %s AI brain; skipping it.", name)
    _chain_cache = chain
    return chain


def _reset_provider_cache():
    """Forget the built provider chain (used by tests)."""
    global _chain_cache
    _chain_cache = None


def get_llm():
    """The main AI brain (first provider in the chain), or the offline Mock."""
    chain = _provider_chain()
    return chain[0][1] if chain else MockLLM()


def llm_info():
    if os.getenv("GROQ_API_KEY"):
        return {"provider": "groq", "model": os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"), "free": True}
    if os.getenv("GOOGLE_API_KEY"):
        return {"provider": "google-gemini", "model": os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"), "free": True}
    if os.getenv("OPENROUTER_API_KEY"):
        return {"provider": "openrouter", "model": os.getenv("OPENROUTER_MODEL", "openrouter/free"), "free": True}
    return {"provider": "mock-rule-based", "model": "deterministic-offline", "free": True}


def _clean_text(content, limit=300):
    """Normalise provider output to one short plain-text line."""
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                parts.append(str(b.get("text", "")))
            elif isinstance(b, str):
                parts.append(b)
        content = " ".join(parts)
    text = " ".join(str(content).split())
    return text[:limit].rstrip() + ("…" if len(text) > limit else "")


def _error_kind(exc):
    """Sort a provider failure into a plain bucket: rate_limit | timeout | error."""
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if (
        "ratelimit" in name
        or "rate_limit" in name
        or "rate limit" in msg
        or "too many requests" in msg
        or "429" in msg
    ):
        return "rate_limit"
    if "timeout" in name or "timed out" in msg or "timeout" in msg:
        return "timeout"
    return "error"


_AGENT_STYLE = (
    "\n\nIMPORTANT — how to reply: Use SUPER SIMPLE everyday English, like "
    "talking to a 12-year-old. Reply in ONE short sentence, max 20 words. "
    "Never use hard or technical words like: utilise, prioritize, optimize, "
    "allocate, congestion, throughput, vehicle, infrastructure, implement. "
    "Use simple words instead: 'cars' not 'vehicles', 'busy road' not 'congestion', "
    "'give the green light first' not 'prioritize'. Say WHAT you did and WHERE, "
    "with numbers if you know them. "
    "Good example: 'Road C has 40 cars waiting, so I gave it a longer green light.' "
    "No lists, no headings, no essay, no follow-up questions."
)


def llm_text(prompt, timeout=None, agent_style=True):
    """One LLM call with graceful fallback across ALL configured providers.

    Providers are tried in order (Groq -> Gemini -> OpenRouter) inside one
    shared time budget. If a backup provider answers, its answer is used and
    one plain note is recorded for the feed. If every provider fails, the
    offline rule-based line is returned and one plain note (never a technical
    error name) is recorded. agent_style=True appends the one-short-sentence,
    super-simple-English instruction used by the coordination agents; the
    chatbot passes False so its answers are not pushed into agent sentences.
    """
    chain = _provider_chain()
    if not chain:
        return MockLLM().invoke(prompt).content
    if agent_style:
        prompt = str(prompt) + _AGENT_STYLE
    budget = LLM_TIMEOUT_SECONDS if timeout is None else timeout
    deadline = time.monotonic() + budget
    kinds = []
    for idx, (name, llm) in enumerate(chain):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            kinds.append("timeout")
            break
        fut = _executor.submit(llm.invoke, prompt)
        try:
            r = fut.result(timeout=remaining)
            if idx > 0:
                _record_event(BACKUP_EVENT)
            return _clean_text(getattr(r, "content", str(r)))
        except FuturesTimeoutError:
            kinds.append("timeout")
            log.warning("AI brain %s was too slow; trying the next one.", name)
        except Exception as e:  # noqa: BLE001 — every provider error means "try the next brain"
            kinds.append(_error_kind(e))
            log.warning("AI brain %s could not answer (%s); trying the next one.", name, type(e).__name__)
            if kinds[-1] == "rate_limit" and idx + 1 < len(chain):
                time.sleep(0.25)  # short pause only — never stall the tick
    if "rate_limit" in kinds:
        _record_event(RATE_LIMIT_EVENT)
    elif "timeout" in kinds:
        _record_event(TIMEOUT_EVENT)
    else:
        _record_event(ERROR_EVENT)
    return MockLLM().invoke(prompt).content
