"""Ask TrafficMind — a fully context-aware chatbot.

Order of answering (same proven pattern as ReliefNet):
1. Deterministic live-number handlers FIRST: questions about queues, waits,
   the busiest road, cars passed, ambulances or the signal plan are answered
   straight from the live simulation state — real numbers, plain English,
   never a canned agent sentence.
2. Otherwise the LLM answers with static project knowledge + a live snapshot.
3. If the LLM is unavailable/slow, a rule fallback summarises the live state.
   MockLLM canned agent lines can never leak out as chat replies.
"""

from .engine import approach_name
from .llm_factory import MockLLM, llm_text
from .words import ambulances, cars, has_have, is_are

KNOWLEDGE = """
TrafficMind is an Agent Based Modeling semester project: a smart city traffic
system where AI agents manage cars, traffic signals and emergency vehicles at
four city junctions to cut waiting time.

The agents (built with LangGraph):
- Coordinator (team leader): looks at all roads and makes one plan.
- Signal Agent: gives green lights — the road with the most cars waiting goes
  first, and it keeps things fair so no road waits forever.
- Vehicle Agent: helps cars pick a less busy road when their road is too full.
- Emergency Agent: when an ambulance or fire truck comes, it asks for a green
  light on that road until the ambulance passes.
- Monitoring Agent (the checker): watches waiting times and long lines, and
  asks the team to make a fresh plan when one road is stuck.

How it works: the agents talk to the AI brain (Groq first, then Google
Gemini, then OpenRouter — all free) only every 5 ticks to make a plan. Between those
ticks they follow the last plan with fast simple rules, so the simulation
stays fast. One tick is 10 seconds of traffic time.

Two modes: TrafficMind (smart, changing lights) and Baseline (old fixed
lights — every road gets the same 30 seconds in the same order, and an
ambulance gets no special help). The Compare button runs the same traffic
through both and shows which is better: average wait, longest line, cars
passed, and how long the ambulance waited.

Engines: a pure-Python traffic model (lines of cars, green-light discharge)
runs everywhere, including free hosting. On a computer with Eclipse SUMO
installed, the real SUMO simulator can drive the same dashboard through
TraCI. Everything also works 100% offline with a simple rule-based brain
when no free API key is set.
"""


def _snap(sim):
    return sim.engine.snapshot() if sim is not None else None


def live_number_answer(message, sim):
    """Answer number questions from live state. Returns None if not a number question."""
    q = message.lower()
    if sim is None:
        if any(w in q for w in ["how many", "how much", "queue", "wait", "busiest", "passed", "gone", "through", "finished", "ambulance", "tick", "green"]):
            return (
                "No simulation is running right now, so I have no live numbers yet. "
                "First make a simulation with the New Simulation button, press Start, and then ask me again."
            )
        return None
    snap = _snap(sim)
    m = sim.engine.state()["metrics"]
    b = snap["busiest"]

    if any(w in q for w in ["ambulance", "emergency", "fire truck"]):
        if snap["emergency_active"]:
            at = snap["emergency_at"]
            return (
                f"Yes, an ambulance is on {approach_name(at['junction'], at['approach'])} right now. "
                + (
                    "The Emergency Agent has asked for a green light on that road until it passes."
                    if sim.mode == "trafficmind"
                    else "But this is Baseline mode, so the lights do not change for it. It waits in line like everyone else."
                )
            )
        n = m["emergency_passed"]
        return (
            f"No ambulance is out right now. {ambulances(n)} {has_have(n)} already passed, "
            f"and on average they waited {m['emergency_wait_seconds']} seconds. "
            "You can press the Send Ambulance button to send one."
        )
    if any(w in q for w in ["busiest", "worst road", "most busy", "longest line", "longest queue"]):
        tw = snap["total_waiting"]
        return (
            f"The busiest road right now is {approach_name(b['junction'], b['approach'])} "
            f"with {cars(b['count'])} in line. In total {cars(tw)} {is_are(tw)} waiting (tick {snap['tick']})."
        )
    if "queue" in q or "in line" in q or "waiting" in q and "how many" in q:
        parts = []
        for jid, qs in snap["queues"].items():
            parts.append(f"{jid}: north {qs['north']}, east {qs['east']}, south {qs['south']}, west {qs['west']}")
        return "Cars in line right now — " + "; ".join(parts) + f". Total waiting: {cars(snap['total_waiting'])}."
    if "average wait" in q or "avg wait" in q or ("wait" in q and "long" in q):
        return (
            f"The average wait is {m['avg_wait_seconds']} seconds for cars that already passed. "
            f"Cars still in line have waited about {snap['avg_wait_waiting_seconds']} seconds on average. "
            f"The longest line right now has {cars(snap['max_queue'])}."
        )
    if any(
        w in q
        for w in [
            "how many cars",
            "passed",
            "completed",
            "through",
            "gone through",
            "gone past",
            "finished",
            "crossed",
            "how many have",
            "how many went",
            "how many are done",
            "done so far",
        ]
    ):
        done = m["vehicles_completed"]
        waiting = snap["total_waiting"]
        return (
            f"So far {cars(done)} {has_have(done)} passed through the junctions. "
            f"{cars(waiting)} {is_are(waiting)} still waiting, and it is tick {snap['tick']}."
        )
    if "tick" in q:
        nxt = sim.state()["coordination"]["next_coordination_tick"]
        return (
            f"We are on tick {snap['tick']}. One tick is 10 seconds of traffic time. "
            f"The agents will talk to the AI brain again on tick {nxt}."
        )
    if "green" in q or "signal" in q or "plan" in q:
        greens = ", ".join(f"{jid} → {g} road" for jid, g in sim.engine.green.items())
        return (
            f"The green lights right now: {greens}. "
            + (
                "The Signal Agent gives the green to the road with the most cars waiting."
                if sim.mode == "trafficmind"
                else "This is Baseline mode: the lights just take turns, the same time for every road."
            )
        )
    return None


def _fallback_answer(message, sim):
    """Rule fallback: summarise the live state in plain words."""
    if sim is None:
        return (
            "I can tell you about TrafficMind: it is a smart traffic system where AI agents "
            "change the lights to fit the traffic, and ambulances go first. "
            "Make a simulation with the New Simulation button and I can also answer with live numbers."
        )
    snap = _snap(sim)
    b = snap["busiest"]
    done = snap["vehicles_completed"]
    return (
        f"Here is what is happening now (tick {snap['tick']}): {cars(done)} {has_have(done)} passed, "
        f"{cars(snap['total_waiting'])} {is_are(snap['total_waiting'])} waiting, and the average wait is {snap['avg_wait_seconds']} seconds. "
        f"The busiest road is {approach_name(b['junction'], b['approach'])} with {cars(b['count'])} in line."
    )


def chat_reply(message, sim):
    direct = live_number_answer(message, sim)
    if direct is not None:
        return direct
    context = ""
    if sim is not None:
        snap = _snap(sim)
        b = snap["busiest"]
        context = (
            f"\nLive situation: tick {snap['tick']}, mode {sim.mode}, {snap['vehicles_completed']} cars passed, "
            f"{snap['total_waiting']} waiting, average wait {snap['avg_wait_seconds']} seconds, "
            f"busiest road {approach_name(b['junction'], b['approach'])} with {b['count']} cars in line, "
            f"ambulance active: {snap['emergency_active']}."
        )
    prompt = (
        "You are the friendly helper inside the TrafficMind dashboard. Answer in super simple "
        "everyday English, in 1 to 3 short sentences. Never use hard words. "
        f"Project knowledge: {KNOWLEDGE}\n{context}\nUser asks: {message}"
    )
    reply = llm_text(prompt, agent_style=False)
    if reply.strip() in MockLLM.CANNED:
        return _fallback_answer(message, sim)
    return reply
