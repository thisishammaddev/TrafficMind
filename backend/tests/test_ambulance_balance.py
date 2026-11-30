"""Ambulance reliability at the busiest setting + traffic balance.

The ambulance must have a real fast path even in rush-hour gridlock, and
the busiest city (demand 10 + rush hour) must stay busy but flowing —
lines form and drain, they do not freeze the whole city.
"""

from fastapi.testclient import TestClient

from app.main import app
from app.simulation import Simulation, run_compare

client = TestClient(app)


def test_ambulance_passes_within_a_few_ticks_at_max_demand():
    sim = Simulation(demand=10, rush_hour=True, mode="trafficmind", seed=3)
    for _ in range(5):
        sim.step()
    assert sim.send_ambulance() is not None
    ticks_needed = None
    for i in range(1, 7):
        sim.step()
        if sim.engine.emergencies_passed:
            ticks_needed = i
            break
    assert ticks_needed is not None and ticks_needed <= 6
    assert sim.engine.emergency_waits[-1] <= 6  # ticks, i.e. about a minute
    # After it has passed, the button works again for a new ambulance.
    assert sim.send_ambulance() is not None


def test_busy_city_keeps_flowing():
    sim = Simulation(demand=10, rush_hour=True, mode="trafficmind", seed=42)
    for _ in range(40):
        sim.step()
    m = sim.engine.state()["metrics"]
    assert m["total_waiting"] < m["vehicles_completed"]
    assert m["max_queue"] < 40
    assert m["avg_wait_seconds"] < 90


def test_compare_at_max_demand_trafficmind_wins():
    r = run_compare(demand=10, rush_hour=True, ticks=30, seed=42)
    b, t = r["baseline"]["final"], r["trafficmind"]["final"]
    assert t["avg_wait_seconds"] < b["avg_wait_seconds"]
    assert t["emergency_wait_seconds"] < b["emergency_wait_seconds"]


def test_emergency_endpoint_again_after_passing():
    r = client.post(
        "/simulations", json={"vehicle_demand": 10, "rush_hour": True, "mode": "trafficmind"}
    )
    sid = r.json()["id"]
    client.post(f"/simulations/{sid}/steps", json={"ticks": 5})
    assert client.post(f"/simulations/{sid}/emergency").status_code == 200
    # While one is out: a clear 409 the UI can show as info — never a 500.
    assert client.post(f"/simulations/{sid}/emergency").status_code == 409
    st = None
    for _ in range(6):
        st = client.post(f"/simulations/{sid}/step").json()
        if st["metrics"]["emergency_passed"]:
            break
    assert st is not None and st["metrics"]["emergency_passed"] == 1
    # And once it has passed, a new ambulance can be sent again.
    assert client.post(f"/simulations/{sid}/emergency").status_code == 200
