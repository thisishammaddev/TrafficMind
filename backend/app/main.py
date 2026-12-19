import asyncio
import os

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import simulation as sim_mod
from . import history_db
from .agent_mcp import ask_agent
from .chat import chat_reply
from .engine import engine_info
from .llm_factory import llm_info

app = FastAPI(title="TrafficMind — Multi-Agent Traffic Simulation")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class CreateBody(BaseModel):
    vehicle_demand: int = 5
    rush_hour: bool = False
    mode: str = "trafficmind"


class StepsBody(BaseModel):
    ticks: int = 3


class CompareBody(BaseModel):
    vehicle_demand: int = 5
    rush_hour: bool = True
    ticks: int = 30


class ChatBody(BaseModel):
    message: str
    simulation_id: str | None = None


def _get(sid):
    sim = sim_mod.get_simulation(sid)
    if sim is None:
        raise HTTPException(404, "Simulation not found")
    return sim


def _langsmith_tracing() -> bool:
    """True only when LangSmith tracing is switched on AND a key is set.
    Boolean only — the key itself is never exposed."""
    enabled = os.getenv("LANGSMITH_TRACING", "").strip().lower() in ("1", "true", "yes", "on")
    return enabled and bool(os.getenv("LANGSMITH_API_KEY"))


@app.get("/health")
def health():
    return {
        "status": "ok",
        "llm": llm_info(),
        "engine": engine_info(),
        "langgraph": True,
        "langsmith_tracing": _langsmith_tracing(),
        "mcp": {
            "custom": "TrafficMind MCP + local SQLite history DB",
            "external": "Render official MCP (read-only allowlist)",
            "external_configured": bool(os.getenv("RENDER_API_KEY")),
            "agent_endpoint": "POST /agent",
        },
    }


@app.post("/simulations")
def create(body: CreateBody):
    mode = body.mode if body.mode in ("trafficmind", "baseline") else "trafficmind"
    sim = sim_mod.create_simulation(
        demand=max(1, min(body.vehicle_demand, 10)), rush_hour=body.rush_hour, mode=mode
    )
    state = sim.state()
    history_db.record_state(state)
    return state


@app.get("/simulations")
def list_sims():
    return sim_mod.list_simulations()


@app.get("/simulations/{sid}/state")
def state(sid: str):
    return _get(sid).state()


@app.get("/simulations/{sid}/log")
def log(sid: str):
    return _get(sid).log


@app.post("/simulations/{sid}/start")
def start(sid: str):
    sim = _get(sid)
    sim.status = "running"
    return sim.state()


@app.post("/simulations/{sid}/pause")
def pause(sid: str):
    sim = _get(sid)
    sim.status = "paused"
    return sim.state()


@app.post("/simulations/{sid}/step")
def step(sid: str):
    return _get(sid).step()


@app.post("/simulations/{sid}/steps")
def steps(sid: str, body: StepsBody):
    state = _get(sid).steps(body.ticks)
    history_db.record_state(state)
    return state


@app.post("/simulations/{sid}/reset")
def reset(sid: str):
    old = _get(sid)
    sim = sim_mod.create_simulation(demand=old.demand, rush_hour=old.rush_hour, mode=old.mode)
    sim_mod._sims.pop(sim.id, None)  # drop the fresh id; keep the old one
    sim.id = old.id
    sim_mod._sims[old.id] = sim
    return sim.state()


@app.post("/simulations/{sid}/emergency")
def emergency(sid: str):
    sim = _get(sid)
    spot = sim.send_ambulance()
    if spot is None:
        raise HTTPException(409, "An ambulance is already out")
    st = sim.state()
    st["emergency_started"] = spot
    return st


@app.post("/compare")
def compare(body: CompareBody):
    demand = max(1, min(body.vehicle_demand, 10))
    ticks = max(5, min(body.ticks, 60))
    result = sim_mod.run_compare(demand=demand, rush_hour=body.rush_hour, ticks=ticks)
    history_db.record_comparison(result, demand, body.rush_hour, ticks)
    return result


@app.post("/chat")
def chat(body: ChatBody):
    sim = sim_mod.get_simulation(body.simulation_id) if body.simulation_id else None
    if sim is None:
        # The id was missing or stale (old tab, backend restarted and this is
        # a fresh page state, ...). Answer from the simulation the user most
        # recently made or ran instead of claiming there is none. Only when
        # the server truly holds no simulation do we say so.
        sim = sim_mod.latest_simulation()
    return {"reply": chat_reply(body.message, sim)}


class AgentBody(BaseModel):
    message: str


@app.post("/agent")
def agent(body: AgentBody):
    """Dynamic MCP agent: discovers tools from the custom TrafficMind MCP
    server (local SQLite history DB) and the external Render MCP server at
    runtime, picks the ones fitting the question, and returns the answer
    with a tools_used trace."""
    return ask_agent(body.message)


@app.get("/history/stats")
def history_stats():
    return history_db.run_stats()


@app.websocket("/ws/{sid}")
async def ws(websocket: WebSocket, sid: str):
    await websocket.accept()
    sim = sim_mod.get_simulation(sid)
    if sim is None:
        await websocket.close(code=4404)
        return
    last_tick = -1
    try:
        while True:
            if sim.tick != last_tick or sim.status == "running":
                await websocket.send_json(sim.state())
                last_tick = sim.tick
            await asyncio.sleep(1.0)
    except WebSocketDisconnect:
        return
