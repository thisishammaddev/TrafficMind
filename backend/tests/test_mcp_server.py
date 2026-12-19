"""MCP server tools, exercised end-to-end against the real FastAPI app.

No network: the tools' HTTP client factory is swapped for an httpx
ASGI transport bound to the app, so every tool call runs the actual
backend code in-process. LLM keys are removed so the offline MockLLM
brain carries the coordination ticks, exactly like the other tests.
"""

import asyncio
import re

import httpx
import pytest

import mcp_server
from app import llm_factory
from app.main import app

EXPECTED_TOOLS = {
    "backend_status",
    "create_simulation",
    "step_simulation",
    "get_state",
    "send_ambulance",
    "run_comparison",
    "ask_trafficmind",
    # custom database tools (local SQLite history DB)
    "simulation_stats",
    "list_simulation_runs",
    "best_simulation_run",
    "comparison_history",
}


@pytest.fixture(autouse=True)
def in_process_backend(monkeypatch):
    for key in ("GROQ_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    llm_factory._reset_provider_cache()
    transport = httpx.ASGITransport(app=app)
    monkeypatch.setattr(
        mcp_server,
        "make_client",
        lambda: httpx.AsyncClient(transport=transport, base_url="http://testserver"),
    )
    yield
    llm_factory._reset_provider_cache()


def _sim_id(text: str) -> str:
    match = re.search(r"Simulation ([0-9a-f]+)", text)
    assert match, text
    return match.group(1)


def _number(pattern: str, text: str) -> float:
    match = re.search(pattern, text)
    assert match, text
    return float(match.group(1))


def test_tool_list_has_all_eleven_tools():
    tools = asyncio.run(mcp_server.mcp.list_tools())
    assert {tool.name for tool in tools} == EXPECTED_TOOLS
    # Docstrings are the tool descriptions the MCP client shows — every
    # tool must carry a clear plain-English one.
    assert all(tool.description and len(tool.description) > 40 for tool in tools)


def test_create_step_and_get_state():
    async def scenario():
        created = await mcp_server.create_simulation(vehicle_demand=5, rush_hour=True)
        sim_id = _sim_id(created)
        assert "tick 0" in created

        stepped = await mcp_server.step_simulation(sim_id, ticks=10)
        assert "tick 10" in stepped
        assert _number(r"Cars passed: (\d+)", stepped) > 0

        state = await mcp_server.get_state(sim_id)
        assert "tick 10" in state
        assert "Average wait:" in state
        assert "Busiest road:" in state
        # Compact summary only — never the raw log/history dump.
        assert '"log"' not in state and '"history"' not in state
        return sim_id

    asyncio.run(scenario())


def test_send_ambulance_twice_second_is_friendly():
    async def scenario():
        created = await mcp_server.create_simulation(vehicle_demand=5, rush_hour=True)
        sim_id = _sim_id(created)
        await mcp_server.step_simulation(sim_id, ticks=5)

        first = await mcp_server.send_ambulance(sim_id)
        assert "Ambulance sent!" in first

        second = await mcp_server.send_ambulance(sim_id)
        assert "already on the road" in second

        # In TrafficMind mode it passes quickly once we step.
        stepped = await mcp_server.step_simulation(sim_id, ticks=5)
        assert _number(r"Ambulances passed: (\d+)", stepped) >= 1

    asyncio.run(scenario())


def test_run_comparison_trafficmind_wins():
    result = asyncio.run(
        mcp_server.run_comparison(vehicle_demand=5, rush_hour=True, ticks=30)
    )
    baseline_wait = _number(r"Baseline \(fixed lights\): average wait ([\d.]+) seconds", result)
    trafficmind_wait = _number(
        r"TrafficMind \(smart agents\): average wait ([\d.]+) seconds", result
    )
    assert trafficmind_wait < baseline_wait
    assert "Verdict: TrafficMind wins" in result


def test_backend_status_and_ask_and_bad_inputs():
    async def scenario():
        status = await mcp_server.backend_status()
        assert "backend is running" in status
        assert "mock-rule-based" in status  # no keys in the test env

        created = await mcp_server.create_simulation(vehicle_demand=99, mode="trafficmind")
        sim_id = _sim_id(created)  # demand clamped to 10, still created

        answer = await mcp_server.ask_trafficmind(sim_id, "What is the average wait now?")
        assert answer.strip()

        bad_mode = await mcp_server.create_simulation(mode="magic")
        assert 'I do not know the mode "magic"' in bad_mode

        missing = await mcp_server.get_state("does-not-exist")
        assert "could not find simulation" in missing

    asyncio.run(scenario())
