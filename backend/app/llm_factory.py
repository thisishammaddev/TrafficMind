import os
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

# Hard cap on any single real-LLM call. A slow free provider must never stall
# a simulation tick: on timeout we fall back to the simple rule-based message.
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "20"))
_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="llm-call")
_events = []  # human-readable LLM fallback events, drained by the coordination layer


def _record_event(msg):
    _events.append(msg)


def pop_llm_events():
    """Return (and clear) LLM timeout/error fallback events since the last call."""
    ev = list(_events)
    _events.clear()
    return ev


class MockLLM:
    """Deterministic offline 'brain'. Answers from simple rules, no internet.

    Used when no free API key is set, and as the instant fallback when a real
    provider is too slow. All lines are super simple everyday English.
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


def get_llm():
    """Groq -> Gemini -> OpenRouter -> Mock. Never requires a key."""
    if os.getenv("GROQ_API_KEY"):
        try:
            from langchain_openai import ChatOpenAI

            return ChatOpenAI(
                model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
                api_key=os.getenv("GROQ_API_KEY"),
                base_url="https://api.groq.com/openai/v1",
                temperature=0.2,
            )
        except Exception:
            pass
    if os.getenv("GOOGLE_API_KEY"):
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI

            return ChatGoogleGenerativeAI(
                model=os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
                google_api_key=os.getenv("GOOGLE_API_KEY"),
                temperature=0.2,
            )
        except Exception:
            pass
    if os.getenv("OPENROUTER_API_KEY"):
        try:
            from langchain_openai import ChatOpenAI

            return ChatOpenAI(
                model=os.getenv("OPENROUTER_MODEL", "openrouter/free"),
                api_key=os.getenv("OPENROUTER_API_KEY"),
                base_url="https://openrouter.ai/api/v1",
                temperature=0.2,
            )
        except Exception:
            pass
    return MockLLM()


def llm_info():
    if os.getenv("GROQ_API_KEY"):
        return {"provider": "groq", "model": os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"), "free": True}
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


def llm_text(prompt, timeout=None, agent_style=True):
    """One LLM call with a hard timeout and graceful rule-based fallback.

    agent_style=True appends the one-short-sentence, super-simple-English
    instruction used by the coordination agents. The chatbot passes False so
    its answers do not get pushed into first-person agent sentences.
    """
    llm = get_llm()
    if isinstance(llm, MockLLM):
        return llm.invoke(prompt).content
    timeout = LLM_TIMEOUT_SECONDS if timeout is None else timeout
    if agent_style:
        prompt = (
            str(prompt)
            + "\n\nIMPORTANT — how to reply: Use SUPER SIMPLE everyday English, like "
            "talking to a 12-year-old. Reply in ONE short sentence, max 20 words. "
            "Never use hard or technical words like: utilise, prioritize, optimize, "
            "allocate, congestion, throughput, vehicle, infrastructure, implement. "
            "Use simple words instead: 'cars' not 'vehicles', 'busy road' not 'congestion', "
            "'give the green light first' not 'prioritize'. Say WHAT you did and WHERE, "
            "with numbers if you know them. "
            "Good example: 'Road C has 40 cars waiting, so I gave it a longer green light.' "
            "No lists, no headings, no essay, no follow-up questions."
        )
    fut = _executor.submit(llm.invoke, prompt)
    try:
        r = fut.result(timeout=timeout)
        return _clean_text(getattr(r, "content", str(r)))
    except FuturesTimeoutError:
        _record_event(
            f"The AI brain was too slow (timeout after {timeout:.0f} seconds), so the simple rules were used for this job instead."
        )
        return MockLLM().invoke(prompt).content
    except Exception as e:
        _record_event(
            f"The AI brain had a problem ({type(e).__name__}), so the simple rules were used for this job instead."
        )
        return MockLLM().invoke(prompt).content
