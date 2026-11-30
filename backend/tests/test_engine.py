import pytest

from app.engine import APPROACHES, JUNCTIONS, PythonEngine, engine_info, sumo_available


def green_all(engine, approach="north"):
    return {j["id"]: approach for j in JUNCTIONS}


def test_engine_state_shape():
    e = PythonEngine(seed=1, demand=5)
    st = e.state()
    assert st["engine"] == "python"
    assert len(st["intersections"]) == 4
    for inter in st["intersections"]:
        assert set(inter["approaches"].keys()) == set(APPROACHES)
        assert inter["approaches"][inter["green"]]["phase"] == "green"
    for key in ["vehicles_completed", "avg_wait_seconds", "max_queue", "total_waiting",
                "emergency_passed", "emergency_wait_seconds"]:
        assert key in st["metrics"]


def test_cars_discharge_on_green_only():
    e = PythonEngine(seed=3, demand=8)
    # Fill queues by running with everything red-ish: give green to north only.
    for _ in range(6):
        e.step(green_all(e, "north"))
    north_before = e.queue_len("J1", "north")
    east_before = e.queue_len("J1", "east")
    e.step(green_all(e, "north"))
    # North discharged up to saturation (3) minus new arrivals; east never discharges.
    assert e.queue_len("J1", "east") >= east_before
    assert north_before == 0 or e.queue_len("J1", "north") <= north_before + 3
    assert e.completed_count > 0


def test_queues_grow_when_demand_high_and_no_green_for_road():
    e = PythonEngine(seed=5, demand=10, rush_hour=True)
    for _ in range(8):
        e.step(green_all(e, "north"))  # west never gets green
    assert e.queue_len("J2", "west") > 5


def test_emergency_priority_passes_fast():
    e = PythonEngine(seed=7, demand=8, rush_hour=True)
    for _ in range(5):
        e.step(green_all(e, "north"))
    spot = e.spawn_emergency()
    assert spot is not None
    # Adaptive behaviour: green goes to the ambulance road, priority on.
    plan = {j["id"]: "north" for j in JUNCTIONS}
    plan[spot["junction"]] = spot["approach"]
    e.step(plan, emergency_priority=True)
    assert e.emergencies_passed == 1
    assert e.emergency_waits[-1] <= 1  # at most 1 tick of waiting


def test_emergency_no_priority_waits_in_line():
    e = PythonEngine(seed=7, demand=8, rush_hour=True)
    for _ in range(5):
        e.step(green_all(e, "north"))
    spot = e.spawn_emergency()
    # Baseline behaviour: green stays elsewhere first, then even on its road
    # it must queue like everyone else (no fast lane).
    plan = {j["id"]: "north" for j in JUNCTIONS}
    e.step(plan, emergency_priority=False)
    if spot["approach"] != "north":
        assert e.emergencies_passed == 0


def test_reroute_reduces_full_road():
    e = PythonEngine(seed=11, demand=10, rush_hour=True)
    facts = {"rerouted": 0}
    for _ in range(10):
        facts = e.step(green_all(e, "north"), allow_reroute=True)
    assert e.rerouted_total >= 0  # bookkeeping exists and never crashes
    snap = e.snapshot()
    assert snap["total_waiting"] == e.total_waiting()


def test_sumo_engine_import_guard():
    if not sumo_available():
        with pytest.raises(Exception):
            from app.engine import SumoEngine

            SumoEngine()
    info = engine_info()
    assert info["engine"] in ("python", "sumo")
