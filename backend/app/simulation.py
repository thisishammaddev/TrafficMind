"""Simulation manager: engine + agents + modes, with ReliefNet's proven
performance pattern — real LLM coordination only every 5 ticks (or on an
emergency / a congestion warning), fast rule ticks in between.
"""

import itertools
import uuid

from .agents_graph import build_plan, run_coordination
from .engine import APPROACHES, TICK_SECONDS, approach_name, make_engine
from .llm_factory import pop_llm_events
from .words import cars, has_have, is_are, its_their, seconds

COORDINATION_EVERY = 5
BASELINE_PHASE_TICKS = 3  # fixed-time signals: 30 seconds per road, always

_activity = itertools.count(1)  # stamps each sim whenever it is used


def fixed_plan(tick, junctions):
    """Baseline brain: every road gets the same time, in the same order,
    no matter how many cars are waiting. An ambulance gets NO priority."""
    idx = (tick // BASELINE_PHASE_TICKS) % len(APPROACHES)
    return {j["id"]: APPROACHES[idx] for j in junctions}


class Simulation:
    def __init__(self, demand=5, rush_hour=False, mode="trafficmind", seed=None):
        self.id = uuid.uuid4().hex[:8]
        self.mode = mode
        self.demand = demand
        self.rush_hour = rush_hour
        self.seed = seed if seed is not None else 42
        self.engine = make_engine(seed=self.seed, demand=demand, rush_hour=rush_hour)
        self.last_active = 0  # activity stamp; the chatbot answers from the most recently used sim
        self.status = "idle"  # idle | running | paused
        self.log = []
        self.history = []
        self.last_coordination_tick = 0
        self.next_coordination_tick = 1
        self._needs_replan = False
        self._plan = {}
        self._log(
            0,
            "system",
            "Simulation made. "
            + (
                "TrafficMind is on: the agents will change the lights to fit the traffic."
                if mode == "trafficmind"
                else "Baseline is on: the lights follow a fixed plan, the same time for every road."
            ),
        )

    # -- helpers --------------------------------------------------------
    @property
    def tick(self):
        return self.engine.tick

    def _log(self, tick, agent, message):
        self.log.append({"tick": tick, "agent": agent, "message": message})
        if len(self.log) > 400:
            self.log = self.log[-400:]

    def _monitoring_line(self, snap):
        b = snap["busiest"]
        done = snap["vehicles_completed"]
        waiting = snap["total_waiting"]
        return (
            f"Tick {snap['tick']} done. {cars(done)} {has_have(done)} passed so far. "
            f"Average wait is {snap['avg_wait_seconds']} seconds. "
            f"{cars(waiting)} {is_are(waiting)} still waiting. "
            + (
                f"The busiest road is {approach_name(b['junction'], b['approach'])} with {cars(b['count'])} in line."
                if b["count"] > 0
                else "All roads are clear."
            )
        )

    # -- emergency --------------------------------------------------------
    def send_ambulance(self, spot=None):
        spot = self.engine.spawn_emergency(
            junction=(spot or {}).get("junction"), approach=(spot or {}).get("approach")
        )
        if spot is None:
            return None
        self.last_active = next(_activity)
        self._log(
            self.tick,
            "emergency",
            f"Ambulance coming! It just arrived on {approach_name(spot['junction'], spot['approach'])}. "
            + (
                "Emergency team is asking for a green light on that road."
                if self.mode == "trafficmind"
                else "Baseline lights do not change for ambulances. It must wait in line like everyone else."
            ),
        )
        return spot

    # -- stepping ---------------------------------------------------------
    def step(self):
        self.last_active = next(_activity)
        eng = self.engine
        snap_before = eng.snapshot()
        next_tick = self.tick + 1
        is_coordination = (
            self.mode == "trafficmind"
            and (
                next_tick == 1
                or next_tick % COORDINATION_EVERY == 0
                or snap_before["emergency_active"]
                or self._needs_replan
            )
        )

        if self.mode == "baseline":
            self._plan = fixed_plan(self.tick, eng.state()["intersections"])
            if next_tick == 1 or next_tick % 10 == 0:
                self._log(
                    next_tick,
                    "signal",
                    "Fixed plan: every road gets the same green time (30 seconds), in the same order, "
                    "even if one road is empty and another is full.",
                )
        elif is_coordination:
            plan, messages, needs_replan = run_coordination(
                snap_before,
                dict(eng.green),
                thread_id=f"trafficmind-{self.id}",
                mode=self.mode,
                sim_id=self.id,
                tick=next_tick,
            )
            self._plan = plan
            self.last_coordination_tick = next_tick
            self.next_coordination_tick = next_tick + COORDINATION_EVERY
            self._needs_replan = needs_replan
            for m in messages:
                self._log(next_tick, m["agent"], m["message"])
            for ev in pop_llm_events():
                self._log(next_tick, "llm", ev)
        else:
            self._plan = build_plan(snap_before, dict(eng.green))
            b = snap_before["busiest"]
            if snap_before["emergency_active"]:
                at = snap_before["emergency_at"]
                self._log(
                    next_tick,
                    "emergency",
                    f"The ambulance is still on {approach_name(at['junction'], at['approach'])}. "
                    "That road keeps the green light until it passes. (fast rule path — agents talk to the AI again on tick "
                    f"{self.next_coordination_tick})",
                )
            elif b["count"] > 0:
                self._log(
                    next_tick,
                    "signal",
                    f"Green light stays with the longest line: {approach_name(b['junction'], b['approach'])} "
                    f"has {cars(b['count'])} waiting. (fast rule path — agents talk to the AI again on tick "
                    f"{self.next_coordination_tick})",
                )

        facts = eng.step(
            self._plan,
            allow_reroute=(self.mode == "trafficmind"),
            emergency_priority=(self.mode == "trafficmind"),
        )
        if facts.get("rerouted"):
            n = facts["rerouted"]
            self._log(
                self.tick,
                "vehicle",
                f"{cars(n)} moved to a less busy road because {its_their(n)} road was too full.",
            )
        if facts.get("emergency_passed"):
            waits = eng.emergency_waits
            self._log(
                self.tick,
                "emergency",
                f"The ambulance passed the junction. It waited only {seconds(waits[-1] * TICK_SECONDS)}.",
            )

        snap = eng.snapshot()
        self._log(self.tick, "monitor", self._monitoring_line(snap))
        st = eng.state()
        self.history.append(
            {
                "tick": self.tick,
                "vehicles_completed": st["metrics"]["vehicles_completed"],
                "avg_wait_seconds": st["metrics"]["avg_wait_seconds"],
                "total_waiting": st["metrics"]["total_waiting"],
                "max_queue": st["metrics"]["max_queue"],
            }
        )
        if len(self.history) > 300:
            self.history = self.history[-300:]
        return self.state()

    def steps(self, n):
        n = max(1, min(int(n), 20))
        out = None
        for _ in range(n):
            out = self.step()
        return out

    # -- state ------------------------------------------------------------
    def state(self):
        st = self.engine.state()
        st.update(
            {
                "id": self.id,
                "status": self.status,
                "mode": self.mode,
                "demand": self.demand,
                "rush_hour": self.rush_hour,
                "history": self.history,
                "log": self.log[-120:],
                "coordination": {
                    "last_coordination_tick": self.last_coordination_tick,
                    "next_coordination_tick": self.next_coordination_tick,
                },
            }
        )
        return st


# -- manager ---------------------------------------------------------------
_sims = {}
_counter = itertools.count(1)


def create_simulation(demand=5, rush_hour=False, mode="trafficmind", seed=None):
    if seed is None:
        seed = 1000 + next(_counter)
    sim = Simulation(demand=demand, rush_hour=rush_hour, mode=mode, seed=seed)
    sim.last_active = next(_activity)
    _sims[sim.id] = sim
    return sim


def get_simulation(sid):
    return _sims.get(sid)


def latest_simulation():
    """The simulation the user most recently made or ran — the chatbot's
    fallback when the id it was given is stale (e.g. the page was opened
    before a backend restart, or an old tab). None only when the server
    truly holds no simulation at all."""
    if not _sims:
        return None
    return max(_sims.values(), key=lambda s: s.last_active)


def list_simulations():
    return [
        {"id": s.id, "mode": s.mode, "status": s.status, "tick": s.tick} for s in _sims.values()
    ]


def run_compare(demand=5, rush_hour=True, ticks=30, seed=42):
    """Same traffic, both brains, stepped side by side.

    At tick 10 an ambulance is sent to the busiest road — the same road in
    both runs — so the comparison shows what each brain does with the same
    emergency: Baseline makes it wait in line, TrafficMind lets it jump the
    line and go first.
    """
    sims = {
        mode: Simulation(demand=demand, rush_hour=rush_hour, mode=mode, seed=seed)
        for mode in ("baseline", "trafficmind")
    }
    for t in range(ticks):
        if t == 10:
            bj, ba, _ = sims["baseline"].engine.busiest()
            for sim in sims.values():
                sim.send_ambulance(spot={"junction": bj, "approach": ba})
        for sim in sims.values():
            sim.step()
    return {
        mode: {"final": sim.engine.state()["metrics"], "history": sim.history}
        for mode, sim in sims.items()
    }
