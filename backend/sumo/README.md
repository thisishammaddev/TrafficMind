# SUMO files for TrafficMind

This folder holds the Eclipse SUMO side of TrafficMind — a 2x2 grid of
signalised junctions, the same city the built-in Python engine models.

| File | What it is |
|---|---|
| `grid.nod.xml` | Junctions (nodes): J1–J4 with traffic lights + entry points |
| `grid.edg.xml` | Roads (edges): approach roads, roads between junctions, exits |
| `grid.con.xml` | Which road connects to which at each junction |
| `grid.typ.xml` | Road type: 1 lane, city speed |
| `generate_network.py` | Builds `grid.net.xml`, `grid.rou.xml`, `grid.sumocfg` using SUMO's `netconvert` |

## Use the real SUMO engine locally

1. Install Eclipse SUMO (https://eclipse.dev/sumo/) and set `SUMO_HOME`
   to its install folder.
2. Run `python generate_network.py` in this folder once.
3. In `backend/.env` set `TRAFFIC_ENGINE=sumo` (or leave `auto` — SUMO is
   picked automatically when it is installed).
4. Start the backend as usual. `/health` will report `"engine": "sumo"`.

On servers without SUMO (like Render free tier) the Python engine is used
instead — same dashboard, same agents, same API.
