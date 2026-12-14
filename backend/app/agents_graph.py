"""LangGraph multi-agent coordination for TrafficMind.

Graph: Coordinator -> Signal -> Vehicle -> Emergency -> Monitoring.
All five agents share one state (the traffic snapshot + the signal plan).
The Monitoring agent is the checker: if one road is stuck for too long it
flags the plan, and the simulation runs a fresh coordination on the next
tick (the reflection loop).

The real thinking (which road gets the green light) is a clear rule set so
it works offline and is easy to explain: emergency first, then the road
with the most cars waiting, with a fairness touch so no road starves.
The LLM writes the plain-English explanation of that plan in the feed.
"""

from concurrent.futures import ThreadPoolExecutor

from .engine import APPROACHES, approach_name
from .llm_factory import llm_text
from .words import cars

CONGESTION_QUEUE = 12  # a line longer than this is "stuck" — checker flags it


def build_plan(snapshot, current_green):
    """Pick the green road for every junction. Pure rules, fully explainable.

    1. If an ambulance is waiting at a junction, its road gets the green.
    2. Else the road with the most cars waiting gets the green.
    3. Fairness: a road that has waited with a long line while another road
       with only a few more cars kept the green still gets its turn — the
       longest line wins, ties go to the road that is not green now.
    """
    plan = {}
    queues = snapshot["queues"]
    em = snapshot.get("emergency_at")
    for jid, qs in queues.items():
        if em and em["junction"] == jid:
            plan[jid] = em["approach"]
            continue
        best = max(APPROACHES, key=lambda a: (qs[a], a != current_green.get(jid)))
        plan[jid] = best
    return plan


def _snapshot_words(snap):
    b = snap["busiest"]
    return (
        f"It is tick {snap['tick']}. {cars(snap['total_waiting'])} waiting in total. "
        f"The busiest road is {approach_name(b['junction'], b['approach'])} with {cars(b['count'])} waiting. "
        f"On average each car that passed waited {snap['avg_wait_seconds']} seconds. "
        f"{cars(snap['vehicles_completed'])} passed so far."
        + (
            f" An ambulance is waiting on {approach_name(snap['emergency_at']['junction'], snap['emergency_at']['approach'])}."
            if snap.get("emergency_active")
            else " There is no ambulance right now."
        )
    )


ROLES = ["coordinator", "signal", "vehicle", "emergency", "monitoring"]

ROLE_PROMPTS = {
    "coordinator": "You are the traffic coordinator, the team leader of a city traffic team. "
    "Look at this traffic and say your plan in one simple sentence: {words}",
    "signal": "You work on the traffic signal team. You give green lights to roads. "
    "Say which kind of road gets the green light first and why, in one simple sentence. Traffic now: {words}",
    "vehicle": "You work on the vehicle team. You help cars pick good roads. "
    "Say what cars do when their road is too full, in one simple sentence. Traffic now: {words}",
    "emergency": "You work on the emergency team. You help ambulances and fire trucks. "
    "Say what happens when an ambulance comes, in one simple sentence. Traffic now: {words}",
    "monitoring": "You are the checker. You watch waiting times and long lines of cars. "
    "Say what you watch and when you tell the team to make a new plan, in one simple sentence. Traffic now: {words}",
}


def _prefetch_llm_texts(snapshot):
    """Call the LLM for all five agents in parallel (one round, not five slow ones)."""
    words = _snapshot_words(snapshot)
    prompts = {r: ROLE_PROMPTS[r].format(words=words) for r in ROLES}
    with ThreadPoolExecutor(max_workers=5) as ex:
        results = list(ex.map(lambda r: llm_text(prompts[r]), ROLES))
    return dict(zip(ROLES, results))


def build_graph():
    """Build the LangGraph coordination graph (compiled once, reused)."""
    from langgraph.graph import StateGraph, END
    from typing import TypedDict

    class AgentState(TypedDict, total=False):
        snapshot: dict
        current_green: dict
        plan: dict
        texts: dict
        messages: list
        needs_replan: bool

    def coordinator(state):
        snap = state["snapshot"]
        plan = build_plan(snap, state.get("current_green", {}))
        msgs = list(state.get("messages", []))
        msgs.append({"agent": "coordinator", "message": state["texts"]["coordinator"]})
        return {"plan": plan, "messages": msgs}

    def signal(state):
        snap = state["snapshot"]
        plan = state["plan"]
        b = snap["busiest"]
        msgs = list(state.get("messages", []))
        msgs.append({"agent": "signal", "message": state["texts"]["signal"]})
        msgs.append(
            {
                "agent": "signal",
                "message": (
                    f"Green light plan: {approach_name(b['junction'], b['approach'])} has the longest line "
                    f"({cars(b['count'])}), so it gets the green light now."
                ),
            }
        )
        return {"messages": msgs}

    def vehicle(state):
        msgs = list(state.get("messages", []))
        msgs.append({"agent": "vehicle", "message": state["texts"]["vehicle"]})
        return {"messages": msgs}

    def emergency(state):
        snap = state["snapshot"]
        msgs = list(state.get("messages", []))
        if snap.get("emergency_active"):
            at = snap["emergency_at"]
            msgs.append(
                {
                    "agent": "emergency",
                    "message": (
                        f"Ambulance coming! It is on {approach_name(at['junction'], at['approach'])}. "
                        "I asked the coordinator to give that road the green light until it passes."
                    ),
                }
            )
        else:
            msgs.append({"agent": "emergency", "message": state["texts"]["emergency"]})
        return {"messages": msgs}

    def monitoring(state):
        snap = state["snapshot"]
        msgs = list(state.get("messages", []))
        stuck = snap["max_queue"] >= CONGESTION_QUEUE
        if stuck:
            b = snap["busiest"]
            msgs.append(
                {
                    "agent": "monitoring",
                    "message": (
                        f"Checker warning: {approach_name(b['junction'], b['approach'])} has {cars(b['count'])} "
                        "in line. That is too many. I asked the team to make a fresh plan on the next tick."
                    ),
                }
            )
        return {"messages": msgs, "needs_replan": stuck}

    g = StateGraph(AgentState)
    g.add_node("coordinator", coordinator)
    g.add_node("signal", signal)
    g.add_node("vehicle", vehicle)
    g.add_node("emergency", emergency)
    g.add_node("monitoring", monitoring)
    g.set_entry_point("coordinator")
    g.add_edge("coordinator", "signal")
    g.add_edge("signal", "vehicle")
    g.add_edge("vehicle", "emergency")
    g.add_edge("emergency", "monitoring")
    g.add_edge("monitoring", END)

    try:
        from .db import checkpointer

        cp = checkpointer()
        if cp is not None:
            return g.compile(checkpointer=cp)
    except Exception:
        pass
    return g.compile()


_GRAPH = None


def get_graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_graph()
    return _GRAPH


def run_coordination(snapshot, current_green, thread_id="sim", mode=None, sim_id=None, tick=None):
    """One full agent coordination round. Returns (plan, messages, needs_replan).

    The run_name/tags/metadata only label the run for LangSmith tracing
    (active when LANGSMITH_TRACING=true and LANGSMITH_API_KEY are set);
    with tracing off they change nothing.
    """
    texts = _prefetch_llm_texts(snapshot)
    graph = get_graph()
    metadata = {
        key: value
        for key, value in (("sim_id", sim_id), ("tick", tick), ("mode", mode))
        if value is not None
    }
    out = graph.invoke(
        {"snapshot": snapshot, "current_green": current_green, "texts": texts, "messages": []},
        config={
            "configurable": {"thread_id": thread_id},
            "run_name": "trafficmind-coordination",
            "tags": ["trafficmind"] + ([mode] if mode else []),
            "metadata": metadata,
        },
    )
    return out.get("plan", {}), out.get("messages", []), bool(out.get("needs_replan"))
