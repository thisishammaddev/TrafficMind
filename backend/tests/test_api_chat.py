from fastapi.testclient import TestClient

from app.llm_factory import MockLLM
from app.main import app

client = TestClient(app)


def _make_sim(mode="trafficmind"):
    r = client.post("/simulations", json={"vehicle_demand": 6, "rush_hour": False, "mode": mode})
    assert r.status_code == 200
    return r.json()


def test_health():
    r = client.get("/health")
    d = r.json()
    assert d["status"] == "ok"
    assert d["llm"]["provider"] in ("groq", "google-gemini", "openrouter", "mock-rule-based")
    assert d["engine"]["engine"] in ("python", "sumo")
    assert d["langgraph"] is True


def test_create_step_state_flow():
    st = _make_sim()
    sid = st["id"]
    r = client.post(f"/simulations/{sid}/steps", json={"ticks": 3})
    assert r.status_code == 200
    assert r.json()["tick"] == 3
    r = client.get(f"/simulations/{sid}/state")
    assert r.json()["tick"] == 3
    r = client.get(f"/simulations/{sid}/log")
    assert isinstance(r.json(), list) and len(r.json()) > 0


def test_start_pause_reset():
    st = _make_sim()
    sid = st["id"]
    assert client.post(f"/simulations/{sid}/start").json()["status"] == "running"
    assert client.post(f"/simulations/{sid}/pause").json()["status"] == "paused"
    client.post(f"/simulations/{sid}/steps", json={"ticks": 2})
    assert client.post(f"/simulations/{sid}/reset").json()["tick"] == 0


def test_emergency_endpoint():
    st = _make_sim()
    sid = st["id"]
    client.post(f"/simulations/{sid}/steps", json={"ticks": 2})
    r = client.post(f"/simulations/{sid}/emergency")
    assert r.status_code == 200
    assert "emergency_started" in r.json()
    r2 = client.post(f"/simulations/{sid}/emergency")
    assert r2.status_code == 409  # second ambulance while one is out


def test_compare_endpoint():
    r = client.post("/compare", json={"vehicle_demand": 5, "rush_hour": False, "ticks": 20})
    assert r.status_code == 200
    d = r.json()
    assert d["trafficmind"]["final"]["avg_wait_seconds"] <= d["baseline"]["final"]["avg_wait_seconds"]
    assert d["trafficmind"]["final"]["emergency_wait_seconds"] < d["baseline"]["final"]["emergency_wait_seconds"]


def test_chat_live_numbers_match_state():
    st = _make_sim()
    sid = st["id"]
    client.post(f"/simulations/{sid}/steps", json={"ticks": 6})
    state = client.get(f"/simulations/{sid}/state").json()
    r = client.post("/chat", json={"simulation_id": sid, "message": "How many cars have passed so far?"})
    reply = r.json()["reply"]
    assert str(state["metrics"]["vehicles_completed"]) in reply
    r = client.post("/chat", json={"simulation_id": sid, "message": "Which road is the busiest?"})
    reply = r.json()["reply"]
    assert "cars in line" in reply


def test_chat_avg_wait_answer():
    st = _make_sim()
    sid = st["id"]
    client.post(f"/simulations/{sid}/steps", json={"ticks": 6})
    state = client.get(f"/simulations/{sid}/state").json()
    r = client.post("/chat", json={"simulation_id": sid, "message": "What is the average wait?"})
    assert str(state["metrics"]["avg_wait_seconds"]) in r.json()["reply"]


def test_chat_never_leaks_canned_lines():
    st = _make_sim()
    sid = st["id"]
    client.post(f"/simulations/{sid}/steps", json={"ticks": 2})
    for q in ["Tell me about this project", "What do the agents do?", "How does TrafficMind work?"]:
        r = client.post("/chat", json={"simulation_id": sid, "message": q})
        assert r.json()["reply"].strip() not in MockLLM.CANNED


def test_chat_no_sim_numbers_question():
    from app import simulation as sim_mod

    sim_mod._sims.clear()
    r = client.post("/chat", json={"message": "How many cars are waiting right now?"})
    assert "No simulation is running" in r.json()["reply"]
