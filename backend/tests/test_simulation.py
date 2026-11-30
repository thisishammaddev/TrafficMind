from app.simulation import Simulation, run_compare


def test_simulation_steps_and_state_shape():
    sim = Simulation(demand=5, mode="trafficmind", seed=42)
    for _ in range(3):
        sim.step()
    st = sim.state()
    assert st["tick"] == 3
    assert st["mode"] == "trafficmind"
    assert "coordination" in st and "history" in st and "log" in st
    assert len(st["history"]) == 3
    agents = {e["agent"] for e in st["log"]}
    assert "monitor" in agents


def test_coordination_every_5_ticks():
    sim = Simulation(demand=5, mode="trafficmind", seed=42)
    sim.step()  # tick 1 = first coordination
    assert sim.last_coordination_tick == 1
    for _ in range(3):
        sim.step()
    assert sim.last_coordination_tick == 1  # ticks 2-4 are fast rule ticks
    sim.step()  # tick 5
    assert sim.last_coordination_tick == 5
    assert sim.next_coordination_tick == 10


def test_coordination_log_has_all_agents():
    sim = Simulation(demand=5, mode="trafficmind", seed=42)
    sim.step()
    agents = {e["agent"] for e in sim.log if e["tick"] == 1}
    assert {"coordinator", "signal", "vehicle", "emergency"} <= agents


def test_fast_tick_log_mentions_fast_rule_path():
    sim = Simulation(demand=6, mode="trafficmind", seed=42)
    for _ in range(3):
        sim.step()
    msgs = " ".join(e["message"] for e in sim.log if e["tick"] == 3)
    assert "fast rule path" in msgs


def test_baseline_uses_fixed_rotation():
    sim = Simulation(demand=5, mode="baseline", seed=42)
    greens = []
    for _ in range(7):
        sim.step()
        greens.append(sim.engine.green["J1"])
    # Fixed plan changes only every 3 ticks, same order for every junction.
    assert greens[0] == greens[1] == greens[2]
    assert greens[3] == greens[4] == greens[5]
    assert greens[0] != greens[3]


def test_ambulance_flow_and_log():
    sim = Simulation(demand=6, rush_hour=True, mode="trafficmind", seed=9)
    for _ in range(4):
        sim.step()
    spot = sim.send_ambulance()
    assert spot is not None
    assert sim.send_ambulance() is None  # only one at a time
    for _ in range(3):
        sim.step()
        if sim.engine.emergencies_passed:
            break
    assert sim.engine.emergencies_passed == 1
    msgs = " ".join(e["message"] for e in sim.log)
    assert "Ambulance" in msgs


def test_compare_trafficmind_beats_baseline_busy():
    r = run_compare(demand=5, rush_hour=False, ticks=30, seed=42)
    b, t = r["baseline"]["final"], r["trafficmind"]["final"]
    assert t["avg_wait_seconds"] < b["avg_wait_seconds"]
    assert t["emergency_wait_seconds"] < b["emergency_wait_seconds"]
    assert t["vehicles_completed"] >= b["vehicles_completed"]


def test_compare_trafficmind_beats_baseline_rush_hour():
    r = run_compare(demand=5, rush_hour=True, ticks=30, seed=42)
    b, t = r["baseline"]["final"], r["trafficmind"]["final"]
    assert t["avg_wait_seconds"] < b["avg_wait_seconds"]
    assert t["emergency_wait_seconds"] < b["emergency_wait_seconds"]
    assert t["emergency_wait_seconds"] <= 20  # ambulance goes almost straight through
