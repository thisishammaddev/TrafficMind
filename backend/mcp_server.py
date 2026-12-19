"""TrafficMind MCP server — let an AI assistant drive the traffic simulation.

MCP (Model Context Protocol) is a standard way for AI apps such as Claude
Desktop, Cursor, or VS Code to use tools from another program. This file
offers TrafficMind as such a set of tools: an AI assistant can create a
simulation, move it forward, send an ambulance, compare the two brains,
and ask questions about the traffic.

It is a thin adapter over the normal TrafficMind REST API, so the MCP
client drives the SAME live backend that the web dashboard shows. Start
the backend first (``uvicorn app.main:app``), then run this file:

    cd backend && python mcp_server.py

If the backend lives somewhere else, point TRAFFICMIND_API_URL at it,
for example TRAFFICMIND_API_URL=https://your-backend.onrender.com.
"""

import os

import httpx
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("TrafficMind")

DEFAULT_API_URL = "http://127.0.0.1:8000"


def make_client() -> httpx.AsyncClient:
    """Make the HTTP client that talks to the TrafficMind backend.

    Kept as its own small factory so tests can swap in an in-process
    transport and exercise the tools without any network.
    """
    base_url = os.getenv("TRAFFICMIND_API_URL", DEFAULT_API_URL).rstrip("/")
    # Generous timeout: a 30-tick comparison includes real AI meetings.
    return httpx.AsyncClient(base_url=base_url, timeout=180.0)


def _unreachable_message() -> str:
    base_url = os.getenv("TRAFFICMIND_API_URL", DEFAULT_API_URL)
    return (
        f"I could not reach the TrafficMind backend at {base_url}. "
        "Please start it first (cd backend && uvicorn app.main:app), "
        "or set TRAFFICMIND_API_URL to where it is running, then try again."
    )


async def _call(method: str, path: str, json: dict | None = None):
    """One backend request. Returns (status_code, data, error_message).

    Exactly one of ``data`` / ``error_message`` is set, so tools can turn
    every failure into a clear plain-English message instead of raising.
    """
    try:
        async with make_client() as client:
            response = await client.request(method, path, json=json)
    except httpx.HTTPError:
        return None, None, _unreachable_message()
    try:
        data = response.json()
    except ValueError:
        data = None
    if response.status_code >= 400:
        detail = (data or {}).get("detail") if isinstance(data, dict) else None
        return response.status_code, data, str(detail or f"The backend answered with error {response.status_code}.")
    return response.status_code, data, None


def _fmt_seconds(value) -> str:
    seconds = round(float(value or 0), 1)
    return str(int(seconds)) if seconds == int(seconds) else str(seconds)


def _busiest_road(state: dict) -> str | None:
    """The road with the longest line, worked out from the junction queues."""
    best = None
    for junction in state.get("intersections", []):
        for approach, info in (junction.get("approaches") or {}).items():
            queue = info.get("queue", 0)
            if best is None or queue > best[2]:
                best = (junction.get("id"), approach, queue)
    if best is None or best[2] == 0:
        return "all roads are clear"
    junction_id, approach, queue = best
    return f"the {approach} road at {junction_id} ({queue} car{'s' if queue != 1 else ''} in line)"


def _summary(state: dict) -> str:
    """The compact, plain-English summary every tool reports — never the
    full raw state with its log and history."""
    metrics = state.get("metrics", {})
    mode = "TrafficMind (smart agents)" if state.get("mode") == "trafficmind" else "Baseline (fixed lights)"
    lines = [
        f"Simulation {state.get('id')} — {mode}, tick {state.get('tick')} "
        f"(1 tick = 10 seconds of traffic).",
        f"Cars passed: {metrics.get('vehicles_completed', 0)}. "
        f"Cars waiting now: {metrics.get('total_waiting', 0)}. "
        f"Longest line: {metrics.get('max_queue', 0)} cars.",
        f"Average wait: {_fmt_seconds(metrics.get('avg_wait_seconds'))} seconds per car.",
        f"Ambulances passed: {metrics.get('emergency_passed', 0)}"
        + (
            f" (average ambulance wait {_fmt_seconds(metrics.get('emergency_wait_seconds'))} seconds)."
            if metrics.get("emergency_passed")
            else "."
        )
        + (" An ambulance is on the road right now." if metrics.get("emergency_active") else ""),
        f"Busiest road: {_busiest_road(state)}.",
    ]
    return "\n".join(lines)


@mcp.tool()
async def backend_status() -> str:
    """Check that the TrafficMind backend is running, and see which AI
    brain and traffic engine it is using. Use this first if anything
    else fails."""
    _, data, error = await _call("GET", "/health")
    if error:
        return error
    llm = data.get("llm", {})
    engine = data.get("engine", {})
    tracing = "on" if data.get("langsmith_tracing") else "off"
    return (
        f"TrafficMind backend is running (status: {data.get('status')}).\n"
        f"AI brain: {llm.get('provider')} • {llm.get('model')} (free).\n"
        f"Traffic engine: {engine.get('engine')}.\n"
        f"Agents: LangGraph team of 5. LangSmith tracing: {tracing}."
    )


@mcp.tool()
async def create_simulation(vehicle_demand: int = 5, rush_hour: bool = True, mode: str = "trafficmind") -> str:
    """Create a new traffic simulation and return its id plus a starting
    summary. vehicle_demand is how busy the streets are, from 1 (quiet)
    to 10 (very busy). rush_hour adds even more cars. mode is
    "trafficmind" for the smart AI agents, or "baseline" for old fixed
    traffic lights with no brain. Remember the simulation id — the other
    tools need it."""
    if mode not in ("trafficmind", "baseline"):
        return (
            f'I do not know the mode "{mode}". Please use "trafficmind" '
            '(smart AI agents) or "baseline" (old fixed lights).'
        )
    demand = max(1, min(int(vehicle_demand), 10))
    _, data, error = await _call(
        "POST",
        "/simulations",
        json={"vehicle_demand": demand, "rush_hour": bool(rush_hour), "mode": mode},
    )
    if error:
        return error
    return "New simulation created.\n" + _summary(data)


@mcp.tool()
async def step_simulation(sim_id: str, ticks: int = 1) -> str:
    """Move a simulation forward by some ticks (1 tick = 10 seconds of
    traffic; between 1 and 60 ticks at a time) and return a short summary
    of how the traffic looks afterwards."""
    total = max(1, min(int(ticks), 60))
    state = None
    remaining = total
    while remaining > 0:
        # The backend accepts at most 20 ticks per request, so chunk it.
        chunk = min(20, remaining)
        _, state, error = await _call("POST", f"/simulations/{sim_id}/steps", json={"ticks": chunk})
        if error:
            if "not found" in error.lower():
                return f"I could not find simulation {sim_id}. It may be from before a backend restart — please create a new simulation."
            return error
        remaining -= chunk
    return f"Moved forward {total} tick{'s' if total != 1 else ''}.\n" + _summary(state)


@mcp.tool()
async def get_state(sim_id: str) -> str:
    """Get a short summary of a simulation right now: the tick, how many
    cars have passed, how many are waiting, the longest line, the average
    wait in seconds, ambulance results, and the busiest road."""
    _, data, error = await _call("GET", f"/simulations/{sim_id}/state")
    if error:
        if "not found" in error.lower():
            return f"I could not find simulation {sim_id}. It may be from before a backend restart — please create a new simulation."
        return error
    return _summary(data)


@mcp.tool()
async def send_ambulance(sim_id: str) -> str:
    """Send an ambulance into the simulation, onto the busiest road. In
    TrafficMind mode the agents give it green lights first so it crosses
    fast; in Baseline mode it waits in line like everyone else. Step the
    simulation afterwards to watch it pass."""
    status, data, error = await _call("POST", f"/simulations/{sim_id}/emergency")
    if status == 409:
        return "An ambulance is already on the road — step the simulation and watch it pass first, then you can send another."
    if error:
        if "not found" in error.lower():
            return f"I could not find simulation {sim_id}. It may be from before a backend restart — please create a new simulation."
        return error
    spot = data.get("emergency_started") or {}
    where = (
        f" It arrived on the {spot.get('approach')} road at {spot.get('junction')}."
        if spot.get("junction")
        else ""
    )
    help_line = (
        "The emergency team is asking for a green light on that road."
        if data.get("mode") == "trafficmind"
        else "Baseline lights do not change for ambulances, so it must wait in line."
    )
    return f"Ambulance sent!{where} {help_line}\n" + _summary(data)


@mcp.tool()
async def run_comparison(vehicle_demand: int = 5, rush_hour: bool = True, ticks: int = 30) -> str:
    """Run the same traffic twice — once with Baseline (old fixed lights)
    and once with TrafficMind (smart AI agents) — including an ambulance
    sent to the busiest road, and report who did better. This is the best
    tool for proving TrafficMind works."""
    demand = max(1, min(int(vehicle_demand), 10))
    total_ticks = max(5, min(int(ticks), 60))
    _, data, error = await _call(
        "POST",
        "/compare",
        json={"vehicle_demand": demand, "rush_hour": bool(rush_hour), "ticks": total_ticks},
    )
    if error:
        return error
    baseline = data.get("baseline", {}).get("final", {})
    trafficmind = data.get("trafficmind", {}).get("final", {})

    def line(label: str, final: dict) -> str:
        return (
            f"{label}: average wait {_fmt_seconds(final.get('avg_wait_seconds'))} seconds, "
            f"{final.get('vehicles_completed', 0)} cars passed, "
            f"ambulance wait {_fmt_seconds(final.get('emergency_wait_seconds'))} seconds."
        )

    base_wait = float(baseline.get("avg_wait_seconds") or 0)
    tm_wait = float(trafficmind.get("avg_wait_seconds") or 0)
    if tm_wait < base_wait:
        verdict = (
            f"Verdict: TrafficMind wins — cars wait {_fmt_seconds(base_wait - tm_wait)} seconds "
            "less on average with the smart agents."
        )
    elif tm_wait > base_wait:
        verdict = "Verdict: Baseline did better this time — try a busier demand or rush hour, where the agents help most."
    else:
        verdict = "Verdict: a tie this time — try a busier demand or rush hour, where the agents help most."
    return (
        f"Comparison over {total_ticks} ticks, demand {demand}"
        f"{', rush hour' if rush_hour else ''} — same traffic, both brains.\n"
        + line("Baseline (fixed lights)", baseline)
        + "\n"
        + line("TrafficMind (smart agents)", trafficmind)
        + "\n"
        + verdict
    )


@mcp.tool()
async def ask_trafficmind(sim_id: str, question: str) -> str:
    """Ask TrafficMind a question in plain words about a simulation, for
    example "Which road is the busiest?" or "What is the average wait
    now?". The answer uses the real live numbers from that simulation."""
    _, data, error = await _call(
        "POST", "/chat", json={"message": question, "simulation_id": sim_id}
    )
    if error:
        return error
    return str(data.get("reply") or "TrafficMind had no answer for that question.")


# --- Custom database tools: this MCP server connected to the local SQLite
# history database (app/history_db.py). The backend stores every simulation
# run and comparison there, so these tools answer from real stored data. ---
try:
    from app import history_db as _history
except Exception:  # pragma: no cover - script run outside backend/
    _history = None


@mcp.tool()
async def simulation_stats() -> str:
    """Statistics from the local TrafficMind history database: how many
    simulation runs are stored, total cars passed, average wait across all
    runs, ambulances passed, and how many Baseline-vs-TrafficMind
    comparisons TrafficMind has won."""
    if _history is None:
        return "The local history database is not available from here."
    st = _history.run_stats()
    return (
        f"Stored in the local database: {st['runs']} simulation runs "
        f"({st['smart_runs'] or 0} TrafficMind, {st['baseline_runs'] or 0} Baseline), "
        f"{st['cars']} cars passed in total, average wait "
        f"{_fmt_seconds(st['avg_wait'])} seconds across runs, "
        f"{st['ambulances']} ambulances passed. "
        f"Comparisons stored: {st['comparisons']}, TrafficMind won {st['comparison_wins']}."
    )


@mcp.tool()
async def list_simulation_runs(limit: int = 10) -> str:
    """List the most recent simulation runs stored in the local history
    database, newest first, with mode, tick, cars passed and average wait."""
    if _history is None:
        return "The local history database is not available from here."
    rows = _history.list_runs(limit)
    if not rows:
        return "No simulation runs are stored yet. Create and step a simulation first."
    lines = [
        f"{r['sim_id']} · {r['mode']} · tick {r['tick']} · "
        f"{r['vehicles_completed']} cars passed · avg wait "
        f"{_fmt_seconds(r['avg_wait_seconds'])}s · {r['updated_at']}"
        for r in rows
    ]
    return "Recent stored runs:\n" + "\n".join(lines)


@mcp.tool()
async def best_simulation_run() -> str:
    """The best run in the local history database: the stored simulation
    with the lowest average waiting time, with its mode and numbers."""
    if _history is None:
        return "The local history database is not available from here."
    r = _history.best_run()
    if not r:
        return "No finished runs are stored yet. Create and step a simulation first."
    return (
        f"Best stored run: {r['sim_id']} ({r['mode']}), tick {r['tick']}, "
        f"average wait {_fmt_seconds(r['avg_wait_seconds'])} seconds, "
        f"{r['vehicles_completed']} cars passed, "
        f"{r['emergency_passed']} ambulances passed."
    )


@mcp.tool()
async def comparison_history(limit: int = 10) -> str:
    """Past Baseline-vs-TrafficMind comparisons stored in the local history
    database: average waits, ambulance waits, and who won each time."""
    if _history is None:
        return "The local history database is not available from here."
    rows = _history.list_comparisons(limit)
    if not rows:
        return "No comparisons are stored yet. Run a comparison first."
    lines = [
        f"#{r['id']} demand {r['demand']}, {r['ticks']} ticks: Baseline avg wait "
        f"{_fmt_seconds(r['baseline_avg_wait'])}s vs TrafficMind "
        f"{_fmt_seconds(r['trafficmind_avg_wait'])}s — winner: {r['winner']} "
        f"({r['created_at']})"
        for r in rows
    ]
    return "Stored comparisons:\n" + "\n".join(lines)


if __name__ == "__main__":
    # stdio transport: the MCP client (Claude Desktop, Cursor, VS Code)
    # starts this file as a subprocess and talks to it over stdin/stdout.
    mcp.run()
