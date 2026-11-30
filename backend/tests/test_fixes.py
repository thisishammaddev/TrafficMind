"""Regression tests for the live-site fixes:

- the chatbot must answer from the most recently used simulation when the
  id it was given is stale, and must understand "How many cars have passed?"
- feed lines must never say "1 cars" (grammar pass)
"""

import re

from fastapi.testclient import TestClient

from app import simulation as sim_mod
from app.main import app
from app.simulation import Simulation

client = TestClient(app)


def _make_sim():
    r = client.post("/simulations", json={"vehicle_demand": 6, "rush_hour": False, "mode": "trafficmind"})
    assert r.status_code == 200
    return r.json()


def test_chat_exact_question_with_correct_id():
    st = _make_sim()
    sid = st["id"]
    client.post(f"/simulations/{sid}/steps", json={"ticks": 6})
    state = client.get(f"/simulations/{sid}/state").json()
    # The user's exact words from the live site report — no "so far".
    r = client.post("/chat", json={"simulation_id": sid, "message": "How many cars have passed?"})
    reply = r.json()["reply"]
    assert "No simulation is running" not in reply
    assert str(state["metrics"]["vehicles_completed"]) in reply


def test_chat_stale_id_falls_back_to_most_recently_active_sim():
    sim_mod._sims.clear()
    a = _make_sim()
    _make_sim()  # a second, newer sim that was never run (tick 0)
    client.post(f"/simulations/{a['id']}/steps", json={"ticks": 6})  # A is now the most recently used
    state_a = client.get(f"/simulations/{a['id']}/state").json()
    assert state_a["metrics"]["vehicles_completed"] > 0

    r = client.post("/chat", json={"simulation_id": "stale-id-from-an-old-tab", "message": "How many cars have passed?"})
    reply = r.json()["reply"]
    assert "No simulation is running" not in reply
    assert str(state_a["metrics"]["vehicles_completed"]) in reply
    assert f"tick {state_a['tick']}" in reply


def test_chat_passed_phrasings():
    st = _make_sim()
    sid = st["id"]
    client.post(f"/simulations/{sid}/steps", json={"ticks": 6})
    state = client.get(f"/simulations/{sid}/state").json()
    done = str(state["metrics"]["vehicles_completed"])
    for q in [
        "How many cars have gone through?",
        "How many cars finished so far?",
        "How many cars completed?",
    ]:
        r = client.post("/chat", json={"simulation_id": sid, "message": q})
        assert done in r.json()["reply"], q


def test_feed_grammar_no_bad_plurals():
    sim = Simulation(demand=10, rush_hour=True, mode="trafficmind", seed=42)
    # 20 ticks: with the balanced traffic tuning the city takes a few more
    # ticks before one road is full enough for drivers to switch roads.
    for _ in range(20):
        sim.step()
    # A standalone count of 1 with a plural noun ("1 cars"). The lookbehind
    # keeps honest numbers like "361 cars" and "37.1 seconds" from matching.
    bad = re.compile(r"(?<![\d.])1 (cars|ambulances|seconds)\b")
    for e in sim.log:
        assert not bad.search(e["message"]), e["message"]
    rerouted = [e["message"] for e in sim.log if "moved to a less busy road" in e["message"]]
    assert rerouted, "expected at least one reroute line in a busy 20-tick run"
    for m in rerouted:
        assert re.match(
            r"^\d+ cars? moved to a less busy road because (its|their) road was too full\.$", m
        ), m
