"""Custom MCP + local DB, external Render MCP planning, dynamic /agent."""

import asyncio

import pytest
from fastapi.testclient import TestClient

import mcp_server
from app import agent_mcp, history_db
from app.main import app


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setenv("TRAFFICMIND_HISTORY_DB", str(tmp_path / "history.db"))
    monkeypatch.delenv("RENDER_API_KEY", raising=False)
    return tmp_path


def test_history_db_roundtrip(temp_db):
    history_db.record_state({
        "id": "abc123", "mode": "trafficmind", "demand": 5, "rush_hour": True,
        "tick": 10, "metrics": {"vehicles_completed": 42, "total_waiting": 3,
        "max_queue": 4, "avg_wait_seconds": 12.5, "emergency_passed": 1,
        "emergency_wait_seconds": 10.0}})
    history_db.record_comparison(
        {"baseline": {"final": {"avg_wait_seconds": 40, "emergency_wait_seconds": 110}},
         "trafficmind": {"final": {"avg_wait_seconds": 15, "emergency_wait_seconds": 10}}},
        demand=5, rush_hour=True, ticks=30)
    stats = history_db.run_stats()
    assert stats["runs"] == 1 and stats["cars"] == 42
    assert stats["comparisons"] == 1 and stats["comparison_wins"] == 1
    assert history_db.best_run()["sim_id"] == "abc123"


def test_custom_mcp_db_tools(temp_db):
    history_db.record_state({
        "id": "abc123", "mode": "trafficmind", "demand": 5, "rush_hour": True,
        "tick": 10, "metrics": {"vehicles_completed": 42, "avg_wait_seconds": 12.5,
        "emergency_passed": 1, "emergency_wait_seconds": 10.0}})
    out = asyncio.run(mcp_server.simulation_stats())
    assert "1 simulation runs" in out and "42 cars" in out
    assert "abc123" in asyncio.run(mcp_server.list_simulation_runs())
    assert "Best stored run" in asyncio.run(mcp_server.best_simulation_run())


def test_plan_tools_picks_both_servers():
    custom = {"simulation_stats", "best_simulation_run", "comparison_history",
              "list_simulation_runs"}
    external = {"list_services", "trigger_deploy"}  # write tool must be ignored
    plan = agent_mcp.plan_tools(
        "How many runs are stored, and is the Render service healthy?",
        custom, external & agent_mcp.EXTERNAL_ALLOWLIST)
    servers = {(p["server"], p["tool"]) for p in plan}
    assert ("custom", "simulation_stats") in servers
    assert ("external", "list_services") in servers
    assert all(p["tool"] != "trigger_deploy" for p in plan)


def test_agent_endpoint_uses_custom_mcp_and_reports_external(temp_db):
    history_db.record_state({
        "id": "abc123", "mode": "trafficmind", "demand": 5, "rush_hour": True,
        "tick": 10, "metrics": {"vehicles_completed": 42, "avg_wait_seconds": 12.5,
        "emergency_passed": 1, "emergency_wait_seconds": 10.0}})
    with TestClient(app) as client:
        r = client.post("/agent", json={
            "message": "How many simulation runs are stored, and is Render healthy?"})
    assert r.status_code == 200
    data = r.json()
    assert {"server": "custom", "tool": "simulation_stats"} in data["tools_used"]
    assert "simulation_stats" in data["tools_discovered"]["custom"]
    # No RENDER_API_KEY in tests: graceful, clearly reported, never a crash.
    assert "not configured" in data["external_mcp"]["status"]
    assert "42 cars" in data["reply"]
