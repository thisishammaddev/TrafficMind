# TrafficMind — Autonomous Multi-Agent Traffic Simulation

A smart city traffic system where **AI agents** manage cars, traffic signals
and emergency vehicles at city junctions to cut waiting time.

It is an **Agent Based Modeling** semester project (LangChain & LangGraph
course). Everything is written in simple English — in this README, in the
dashboard, and in the agent activity feed.

## The idea in one minute

Think of one busy junction at 5 PM. One road has 40 cars waiting, another
has only 10. An **old fixed signal** gives every road the same 30 seconds
anyway. **TrafficMind** is smarter:

- The road with 40 cars asks for a longer green light.
- The road with 10 cars is happy with a short one.
- An ambulance is coming → the emergency agent asks for a green light on
  its road until it passes.
- The coordinator agent listens to everyone and makes one fair plan.

Result: cars wait less, and the ambulance goes almost straight through.
The **Compare** button proves it with real numbers (see below).

## The agents and the tools each one uses

All agents are connected with **LangGraph** — one shared "notebook" (the
traffic state) and a fixed talking order: Coordinator → Signal → Vehicle →
Emergency → Monitoring.

| Agent | Its job | Tools it uses |
|---|---|---|
| **Coordinator** (team leader) | Looks at all roads, makes one plan, settles clashes | LangGraph state, the AI brain (LLM), the plan rule set |
| **Signal Agent** | Gives green lights: longest line first, fairly, so no road starves | Signal plan rules, live queue counts from the engine |
| **Vehicle Agent** | Helps cars pick a less busy road when their road is too full | Engine re-routing rule, queue counts |
| **Emergency Agent** | Spots ambulances/fire trucks and gets them a green light until they pass | Emergency events, signal plan override |
| **Monitoring Agent** (the checker) | Watches waiting times and long lines; if one road is stuck, it asks the team to make a fresh plan (reflection loop) | Metrics (average wait, longest line), a stuck-road threshold |

**How the thinking works (the fast trick):** talking to the AI brain is
slow, so the agents only hold a full AI meeting **every 5 ticks** (or right
away when an ambulance comes or a road gets stuck). The other ticks they
follow the last plan with fast simple rules — 1 tick takes a fraction of a
second. In the feed, real AI meetings carry a purple **LLM** badge and fast
rule ticks a grey **RULES** badge.

**AI brain order (all free):** Groq first → Google Gemini → OpenRouter free
models → a built-in simple rule brain (MockLLM) that works 100% offline
with no key at all. AI calls run in parallel with a 20-second timeout, so a
slow provider can never freeze the simulation.

## The two traffic engines

Both engines sit behind one interface and produce the exact same state, so
the agents, API and dashboard never know which one is running
(`TRAFFIC_ENGINE=sumo|python|auto`. This project runs with `python` everywhere — local and cloud — so no SUMO install is needed. `auto`/`sumo` only if you personally want to try the real SUMO program.)

1. **Python engine** (`backend/app/engine.py`) — a pure-Python traffic
   model: 4 junctions in a 2×2 grid, each with 4 approach roads. Cars
   arrive by a demand rate, line up, wait at red, and leave at a fixed
   discharge rate on green. Queues, waits and jams all come out of these
   simple rules. This is what runs on free hosting (Render has no SUMO).
2. **SUMO engine** — the real [Eclipse SUMO](https://eclipse.dev/sumo/)
   simulator, driven from Python through **TraCI**. The network files for
   the same 2×2 grid live in `backend/sumo/` (nodes/edges/connections/
   types + `generate_network.py`). On a computer with SUMO installed, set
   `TRAFFIC_ENGINE=sumo` and the real simulator drives the dashboard.

## Two modes + comparison

- **TrafficMind mode** — smart changing lights + ambulance priority.
- **Baseline mode** — old fixed lights: every road gets the same 30
  seconds in the same order, and an ambulance gets **no** special help.

`POST /compare` runs the same rush-hour traffic through both brains.
Real measured results (30 ticks, demand 5, rush hour, seed 42):

| What we count | Baseline | TrafficMind |
|---|---|---|
| Cars passed | 339 | 353 |
| Average wait | 86.9 sec | **80.1 sec** |
| Longest line | 33 cars | **27 cars** |
| Ambulance wait | 110 sec | **10 sec** |

(In quiet traffic the gap is even bigger: average wait 46.1s → 21.6s.)

## Tech stack

- **Backend:** Python + FastAPI + built-in WebSockets (used instead of
  Socket.IO — same real-time updates, zero extra dependencies)
- **AI:** LangChain + LangGraph (SqliteSaver checkpointer; Postgres ready
  via `DATABASE_URL`)
- **Simulation:** Python engine + optional Eclipse SUMO via TraCI
- **Frontend:** React + TypeScript + Tailwind CSS, charts with **Recharts**
  (used instead of Plotly — much lighter in the browser, same charts), and
  a hand-made animated **SVG city view** instead of a map library — the
  city is a diagram, not a real map, so SVG is simpler and faster
- **Chatbot:** "Ask TrafficMind" — answers number questions (busiest road,
  cars passed, average wait, ambulance, green lights) straight from the
  live simulation first, then the AI brain with full project knowledge

## API

| Call | What it does |
|---|---|
| `GET /health` | Backend status: AI brain (provider/model), engine, LangGraph |
| `POST /simulations` | Make a simulation `{vehicle_demand 1-10, rush_hour, mode}` |
| `GET /simulations` | List simulations |
| `GET /simulations/{id}/state` | Full live state (junctions, cars, metrics, feed) |
| `GET /simulations/{id}/log` | Agent activity feed |
| `POST /simulations/{id}/start` / `/pause` / `/reset` | Playback control |
| `POST /simulations/{id}/step` / `/steps {ticks}` | Move 1 tick / a batch of ticks |
| `POST /simulations/{id}/emergency` | Send an ambulance |
| `POST /compare` | Same traffic, Baseline vs TrafficMind |
| `POST /chat` | Ask TrafficMind `{message, simulation_id?}` |
| `WS /ws/{id}` | Live state stream |

## Run it locally

### 1) Backend

```bash
cd backend
python -m venv .venv
.venv/bin/pip install -r requirements.txt   # Windows: .venv\Scripts\pip
cp .env.example .env                        # then add YOUR free keys (see below)
.venv/bin/uvicorn app.main:app --reload --port 8000
```

Check it: open http://localhost:8000/health — it tells you which AI brain
and which engine are live.

### 2) Your free API keys (optional — it works without any)

Copy `.env.example` to `.env` in the `backend/` folder and fill in any of
these free keys **yourself** (never share a filled `.env`):

- `GROQ_API_KEY` — free at https://console.groq.com (used first)
- `GOOGLE_API_KEY` — free at https://aistudio.google.com (backup 1)
- `OPENROUTER_API_KEY` — free at https://openrouter.ai (backup 2)

With no keys, the simple rule brain runs everything offline — perfect for
a classroom demo with no internet.

### 3) Frontend

```bash
cd frontend
npm install
npm run dev        # open http://localhost:5173
```

The frontend talks to `http://localhost:8000` by default. For a deployed
backend set `VITE_API_URL` (see `frontend/.env.example`).

### 4) SUMO — NOT needed, skip this section

1. Install Eclipse SUMO and set `SUMO_HOME` to its folder.
2. `cd backend/sumo && python generate_network.py` (builds the network).
3. Set `TRAFFIC_ENGINE=sumo` in `backend/.env` and restart the backend.
   `/health` now reports `"engine": "sumo"`.

### 5) Tests

```bash
cd backend && .venv/bin/python -m pytest -q     # 24 tests
cd frontend && npm run build                    # type-check + build
```

## How to demo it (viva-friendly)

1. **New Simulation** (demand 5) → **Start**. Watch cars line up and the
   lights change to fit the traffic. Point at the feed: purple **LLM**
   ticks are real AI meetings, grey **RULES** ticks are the fast plan.
2. Press **Send Ambulance** — the Emergency Agent grabs a green light and
   the ambulance slips through in about 10 seconds.
3. Press **Run Comparison** — same traffic, old fixed lights vs
   TrafficMind: lower average wait, shorter lines, ambulance wait
   110s → 10s.
4. Ask the chatbot: *"Which road is the busiest?"* — it answers with the
   real live numbers.

## MCP server — let an AI assistant drive TrafficMind

MCP (Model Context Protocol) is a standard way for AI apps like Claude
Desktop, Cursor, or VS Code to use tools from another program — this
project offers TrafficMind itself as such a set of tools, so an AI
assistant can create a simulation, step it, send an ambulance, run the
Baseline-vs-TrafficMind comparison, and answer questions about the live
traffic. It talks to the same backend the dashboard shows, so start the
backend first, then run the MCP server:

```bash
cd backend
uvicorn app.main:app          # terminal 1: the normal backend
python mcp_server.py          # terminal 2: the MCP server (stdio)
```

If the backend is not at `http://127.0.0.1:8000`, set
`TRAFFICMIND_API_URL` to its address (for example the Render URL).
Tools: `backend_status`, `create_simulation`, `step_simulation`,
`get_state`, `send_ambulance`, `run_comparison`, `ask_trafficmind`.

Copy-paste config for Claude Desktop / Cursor (adjust the path):

```json
{
  "mcpServers": {
    "trafficmind": {
      "command": "python",
      "args": ["/path/to/TrafficMind/backend/mcp_server.py"],
      "env": { "TRAFFICMIND_API_URL": "http://127.0.0.1:8000" }
    }
  }
}
```

## Custom MCP + External MCP — the dynamic agent (POST /agent)

TrafficMind integrates **two MCP servers**, and one agent uses tools from
both at runtime, chosen per question:

1. **Custom MCP server** (`backend/mcp_server.py`, stdio) — 11 tools. Seven
   drive the live simulation (`backend_status`, `create_simulation`,
   `step_simulation`, `get_state`, `send_ambulance`, `run_comparison`,
   `ask_trafficmind`); four read the **local SQLite history database**
   (`backend/trafficmind_history.db`, every run + comparison is stored):
   `simulation_stats`, `list_simulation_runs`, `best_simulation_run`,
   `comparison_history`.
2. **External MCP server** — Render's official hosted MCP server
   (`https://mcp.render.com/mcp`, streamable HTTP, `RENDER_API_KEY` bearer).
   Read-only allowlist only (`list_services`, `list_deploys`, `get_service`,
   `list_logs`, `get_metrics`, ...): the agent can observe the deployment,
   never change it. Write tools are never called.

`POST /agent` discovers both servers' tools at runtime (`tools/list`),
picks the ones fitting the question, calls them, and returns the answer
with a `tools_used` trace. Demo:

```bash
curl -X POST https://trafficmind-backend-2kpq.onrender.com/agent \
  -H 'content-type: application/json' \
  -d '{"message":"How many runs are stored, what is the best run, and is the Render service healthy?"}'
```

Expected: `tools_used` contains `custom/simulation_stats` (or
`best_simulation_run`) **and** `external/list_services`. One setup step:
set `RENDER_API_KEY` (Render dashboard → Account Settings → API Keys) as an
environment variable on the backend service. Without it the agent still
answers from the custom MCP + database and reports the external server as
"not configured". `GET /health` shows `mcp.external_configured`.

## LangSmith tracing — replay every agent meeting

LangSmith records each agent coordination round (who said what, which
plan was picked, how long the AI calls took) so you can replay and
inspect it step by step in a web page — useful for debugging and for
showing exactly how the agents work. It is optional and off by default;
turn it on with three env vars in `backend/.env` (see `.env.example`):

```bash
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=            # your free key, see below
LANGSMITH_PROJECT=trafficmind
```

Get a free key at [smith.langchain.com](https://smith.langchain.com) →
Settings → API Keys. With tracing on, every coordination round appears
in the `trafficmind` project as a `trafficmind-coordination` run tagged
with the mode, simulation id, and tick. `GET /health` reports
`"langsmith_tracing": true/false` (never the key), and the dashboard
sidebar shows the same on/off line.

## Deployment notes

- **Backend (Render):** root directory `backend`, build
  `pip install -r requirements.txt`, start
  `uvicorn app.main:app --host 0.0.0.0 --port $PORT` (also in
  `render.yaml`). Env vars: the keys from `.env.example` (add them in the
  Render dashboard yourself).
- **Frontend (Vercel):** root directory `frontend`, env var
  `VITE_API_URL=https://<your-backend>.onrender.com`.
- **CI:** `.github/workflows/ci.yml` runs the backend tests and the
  frontend build on every push.
- **Keep-alive:** `.github/workflows/keep-alive.yml` pings the backend
  `/health` every 10 minutes so the free Render service does not sleep
  (set the repo variable `RENDER_BACKEND_URL`).
