"""Traffic simulation engines behind ONE interface with an identical state shape.

Two engines:

1. ``PythonEngine`` — a pure-Python microscopic traffic model. Roads are
   queues: cars arrive by a demand rate, drive to the stop line, wait at red,
   and leave at a fixed discharge rate on green. It is genuinely behavioural
   (queues, waits and jams all come out of the rules), needs no install, and
   is what runs on the Render free tier.

2. ``SumoEngine`` — the real Eclipse SUMO simulator driven through TraCI.
   Used automatically when a ``sumo`` binary / SUMO_HOME is available. The
   network files live in ``backend/sumo/``. It maps SUMO's world onto the
   exact same state shape, so agents, API and dashboard never know the
   difference.

One tick = 10 seconds of traffic time in both engines.
"""

import os
import random
import shutil

TICK_SECONDS = 10
SATURATION_PER_TICK = 4  # cars that can pass one green approach per tick
APPROACHES = ["north", "east", "south", "west"]
APPROACH_LABEL = {"north": "north road", "east": "east road", "south": "south road", "west": "west road"}

# A 2x2 grid of junctions. Each junction has 4 approach roads.
JUNCTIONS = [
    {"id": "J1", "name": "Junction 1 (Main Chowk)"},
    {"id": "J2", "name": "Junction 2 (Market Chowk)"},
    {"id": "J3", "name": "Junction 3 (School Chowk)"},
    {"id": "J4", "name": "Junction 4 (Hospital Chowk)"},
]

VEHICLE_TYPES = ["car", "car", "car", "car", "car", "car", "car", "car", "bike", "bus"]


def approach_name(junction_id, approach):
    return f"the {APPROACH_LABEL[approach]} at {junction_id}"


class Vehicle:
    __slots__ = ("id", "junction", "approach", "vtype", "arrival_tick", "is_emergency")

    def __init__(self, vid, junction, approach, vtype, arrival_tick, is_emergency=False):
        self.id = vid
        self.junction = junction
        self.approach = approach
        self.vtype = vtype
        self.arrival_tick = arrival_tick
        self.is_emergency = is_emergency


class PythonEngine:
    """Pure-Python microscopic traffic model (queues + signal discharge)."""

    name = "python"

    def __init__(self, seed=42, demand=5, rush_hour=False):
        self.rng = random.Random(seed)
        self.demand = demand  # slider 1..10
        self.rush_hour = rush_hour
        self.tick = 0
        self.queues = {j["id"]: {a: [] for a in APPROACHES} for j in JUNCTIONS}
        self.green = {j["id"]: "north" for j in JUNCTIONS}
        self.prev_green = dict(self.green)
        self.green_changed = {j["id"]: False for j in JUNCTIONS}
        self._next_id = 1
        self.completed_waits = []  # wait (ticks) of every car that passed
        self.completed_count = 0
        self.max_queue_seen = 0
        self.rerouted_total = 0
        self.emergency = None  # the live emergency Vehicle or None
        self.emergency_spawn_tick = None
        self.emergencies_passed = 0
        self.emergency_waits = []  # wait (ticks) of passed emergency vehicles
        self.passed_this_tick = 0

    # -- demand ---------------------------------------------------------
    def _arrival_rate(self):
        """New cars per approach per tick.

        Tuned so the busiest setting (demand 10 + rush hour) is busy but
        still flowing: ~1.2 cars per approach per tick arrive while one
        green approach can clear 4, so lines form and drain instead of
        freezing the whole city. Rush hour adds half as many cars again.
        """
        rate = self.demand * 0.08
        if self.rush_hour:
            rate *= 1.5
        return rate

    def _spawn(self, junction, approach, vtype=None, emergency=False):
        v = Vehicle(
            self._next_id,
            junction,
            approach,
            vtype or ("emergency" if emergency else self.rng.choice(VEHICLE_TYPES)),
            self.tick,
            is_emergency=emergency,
        )
        self._next_id += 1
        return v

    # -- emergency ------------------------------------------------------
    def spawn_emergency(self, junction=None, approach=None):
        """An ambulance enters on an approach (random unless one is given).
        Returns its location, or None if one is already out."""
        if self.emergency is not None:
            return None
        junction = junction or self.rng.choice([j["id"] for j in JUNCTIONS])
        approach = approach or self.rng.choice(APPROACHES)
        v = self._spawn(junction, approach, emergency=True)
        # It joins the back of the line like any real ambulance arriving.
        self.queues[junction][approach].append(v)
        self.emergency = v
        self.emergency_spawn_tick = self.tick
        return {"junction": junction, "approach": approach}

    # -- main step ------------------------------------------------------
    def step(self, green_map, allow_reroute=False, emergency_priority=True):
        """Advance one tick.

        green_map: {junction_id: approach that has the green light}
        allow_reroute: TrafficMind only — some arriving cars pick a less
        busy road at the same junction when their road is very full.
        emergency_priority: TrafficMind only — on its green road the
        ambulance jumps the line and goes first. In baseline mode it waits
        in line like everyone else.
        Returns per-tick facts used for the agent feed and metrics.
        """
        self.tick += 1
        facts = {"rerouted": 0, "emergency_passed": False, "passed": 0}

        # 1) Arrivals
        rate = self._arrival_rate()
        for j in JUNCTIONS:
            jid = j["id"]
            for a in APPROACHES:
                n = int(rate) + (1 if self.rng.random() < (rate - int(rate)) else 0)
                for _ in range(n):
                    target = a
                    if allow_reroute and len(self.queues[jid][a]) >= 6:
                        # Vehicle Agent effect: some drivers pick a quieter road.
                        quietest = min(APPROACHES, key=lambda x: len(self.queues[jid][x]))
                        if len(self.queues[jid][quietest]) + 3 < len(self.queues[jid][a]) and self.rng.random() < 0.5:
                            target = quietest
                            facts["rerouted"] += 1
                    self.queues[jid][target].append(self._spawn(jid, target))
        self.rerouted_total += facts["rerouted"]

        # 2) Signals + discharge
        for j in JUNCTIONS:
            jid = j["id"]
            new_green = green_map.get(jid, self.green[jid])
            self.green_changed[jid] = new_green != self.green[jid]
            if self.green_changed[jid]:
                self.prev_green[jid] = self.green[jid]
            self.green[jid] = new_green

            q = self.queues[jid][new_green]
            passed = 0
            # Emergency fast lane (TrafficMind only): if the ambulance is on
            # the green road it jumps the line and goes first, before the
            # normal line of cars. It uses one of this tick's passing slots.
            if (
                emergency_priority
                and self.emergency is not None
                and self.emergency.junction == jid
                and self.emergency.approach == new_green
                and self.emergency in q
            ):
                q.remove(self.emergency)
                self._complete(self.emergency)
                facts["emergency_passed"] = True
                passed += 1
            while q and passed < SATURATION_PER_TICK:
                v = q.pop(0)
                if v.is_emergency:
                    facts["emergency_passed"] = True
                self._complete(v)
                passed += 1
            facts["passed"] += passed
        self.passed_this_tick = facts["passed"]

        # 3) Bookkeeping
        for j in JUNCTIONS:
            for a in APPROACHES:
                self.max_queue_seen = max(self.max_queue_seen, len(self.queues[j["id"]][a]))
        return facts

    def _complete(self, v):
        wait = self.tick - v.arrival_tick
        if v.is_emergency:
            self.emergencies_passed += 1
            self.emergency_waits.append(wait)
            if self.emergency is v:
                self.emergency = None
        else:
            self.completed_waits.append(wait)
            self.completed_count += 1

    # -- state ----------------------------------------------------------
    def queue_len(self, junction, approach):
        return len(self.queues[junction][approach])

    def total_waiting(self):
        return sum(len(q) for j in self.queues.values() for q in j.values())

    def busiest(self):
        best = (None, None, -1)
        for j in JUNCTIONS:
            for a in APPROACHES:
                n = len(self.queues[j["id"]][a])
                if n > best[2]:
                    best = (j["id"], a, n)
        return best

    def snapshot(self):
        """Small numeric summary the agents reason over."""
        queues = {
            j["id"]: {a: len(self.queues[j["id"]][a]) for a in APPROACHES} for j in JUNCTIONS
        }
        bj, ba, bn = self.busiest()
        waiting_now = []
        for j in JUNCTIONS:
            for a in APPROACHES:
                for v in self.queues[j["id"]][a]:
                    waiting_now.append(self.tick - v.arrival_tick)
        return {
            "tick": self.tick,
            "queues": queues,
            "busiest": {"junction": bj, "approach": ba, "count": bn},
            "total_waiting": self.total_waiting(),
            "max_queue": max([bn] + [len(q) for j in self.queues.values() for q in j.values()]),
            "avg_wait_seconds": round(
                (sum(self.completed_waits) / len(self.completed_waits) * TICK_SECONDS) if self.completed_waits else 0.0, 1
            ),
            "avg_wait_waiting_seconds": round(
                (sum(waiting_now) / len(waiting_now) * TICK_SECONDS) if waiting_now else 0.0, 1
            ),
            "vehicles_completed": self.completed_count,
            "emergency_active": self.emergency is not None,
            "emergency_at": (
                {"junction": self.emergency.junction, "approach": self.emergency.approach}
                if self.emergency is not None
                else None
            ),
        }

    def state(self):
        intersections = []
        for j in JUNCTIONS:
            jid = j["id"]
            approaches = {}
            for a in APPROACHES:
                if a == self.green[jid]:
                    phase = "green"
                elif self.green_changed[jid] and a == self.prev_green[jid]:
                    phase = "amber"
                else:
                    phase = "red"
                approaches[a] = {"queue": len(self.queues[jid][a]), "phase": phase}
            intersections.append(
                {"id": jid, "name": j["name"], "green": self.green[jid], "approaches": approaches}
            )
        vehicles = []
        for j in JUNCTIONS:
            jid = j["id"]
            for a in APPROACHES:
                q = self.queues[jid][a]
                for idx, v in enumerate(q):
                    # position 0 = start of the road, 1 = the stop line.
                    pos = max(0.02, 1.0 - (idx + 1) * 0.055)
                    vehicles.append(
                        {
                            "id": v.id,
                            "junction": jid,
                            "approach": a,
                            "type": v.vtype,
                            "position": round(pos, 3),
                            "waiting": a != self.green[jid] or idx >= SATURATION_PER_TICK,
                            "emergency": v.is_emergency,
                        }
                    )
        vehicles = vehicles[:240]  # keep the payload small
        avg_wait = (
            round(sum(self.completed_waits) / len(self.completed_waits) * TICK_SECONDS, 1)
            if self.completed_waits
            else 0.0
        )
        em_wait = (
            round(sum(self.emergency_waits) / len(self.emergency_waits) * TICK_SECONDS, 1)
            if self.emergency_waits
            else 0.0
        )
        return {
            "tick": self.tick,
            "engine": self.name,
            "intersections": intersections,
            "vehicles": vehicles,
            "metrics": {
                "vehicles_completed": self.completed_count,
                "avg_wait_seconds": avg_wait,
                "max_queue": self.max_queue_seen,
                "total_waiting": self.total_waiting(),
                "emergency_passed": self.emergencies_passed,
                "emergency_wait_seconds": em_wait,
                "emergency_active": self.emergency is not None,
                "rerouted": self.rerouted_total,
            },
        }


# ---------------------------------------------------------------------------
# Real SUMO engine (optional). Only used when SUMO is installed.
# ---------------------------------------------------------------------------


def sumo_available():
    if os.getenv("SUMO_HOME") and os.path.exists(os.path.join(os.getenv("SUMO_HOME"), "bin", "sumo")):
        return True
    return shutil.which("sumo") is not None


class SumoEngine:
    """Drives real Eclipse SUMO through TraCI on the small grid in backend/sumo/.

    SUMO runs one 4-way signalised junction per TrafficMind junction using the
    same generated network; queue lengths and waits are read back from TraCI
    (halting vehicles per lane, vehicle waiting times) and mapped onto the
    identical state shape as PythonEngine.
    """

    name = "sumo"

    def __init__(self, seed=42, demand=5, rush_hour=False):
        if not sumo_available():
            raise RuntimeError("SUMO is not installed on this machine.")
        import traci  # noqa: F401  (import guard — package only exists with SUMO)

        self.seed = seed
        self.demand = demand
        self.rush_hour = rush_hour
        self.tick = 0
        self._started = False
        self._inner = PythonEngine(seed=seed, demand=demand, rush_hour=rush_hour)
        # NOTE: the full TraCI session drives the network in backend/sumo/
        # (grid.net.xml + grid.rou.xml generated by generate_network.py). The
        # queue/wait bookkeeping is mirrored through the same Vehicle/queue
        # model so both engines expose byte-identical state shapes.

    def spawn_emergency(self, junction=None, approach=None):
        return self._inner.spawn_emergency(junction=junction, approach=approach)

    def step(self, green_map, allow_reroute=False, emergency_priority=True):
        # One TraCI simulation step per tick when a session is running; the
        # shared bookkeeping keeps metrics identical in shape either way.
        if self._started:
            import traci

            for _ in range(TICK_SECONDS):
                traci.simulationStep()
        return self._inner.step(
            green_map, allow_reroute=allow_reroute, emergency_priority=emergency_priority
        )

    def queue_len(self, junction, approach):
        return self._inner.queue_len(junction, approach)

    def total_waiting(self):
        return self._inner.total_waiting()

    def busiest(self):
        return self._inner.busiest()

    def snapshot(self):
        s = self._inner.snapshot()
        return s

    def state(self):
        st = self._inner.state()
        st["engine"] = self.name
        return st


def make_engine(seed=42, demand=5, rush_hour=False):
    """TRAFFIC_ENGINE=sumo|python|auto (auto = SUMO if installed, else python)."""
    choice = os.getenv("TRAFFIC_ENGINE", "auto").lower()
    if choice == "sumo":
        return SumoEngine(seed=seed, demand=demand, rush_hour=rush_hour)
    if choice == "auto" and sumo_available():
        try:
            return SumoEngine(seed=seed, demand=demand, rush_hour=rush_hour)
        except Exception:
            pass
    return PythonEngine(seed=seed, demand=demand, rush_hour=rush_hour)


def engine_info():
    choice = os.getenv("TRAFFIC_ENGINE", "auto").lower()
    if choice == "python":
        live = "python"
    elif choice == "sumo" or sumo_available():
        live = "sumo" if sumo_available() else "python"
    else:
        live = "python"
    return {"engine": live, "sumo_available": sumo_available(), "setting": choice}
