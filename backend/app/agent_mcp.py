"""Dynamic MCP agent: one question, tools from BOTH MCP servers.

1. CUSTOM MCP server — backend/mcp_server.py (this project), spoken to over
   real MCP stdio. Its database tools read the local SQLite history DB.
2. EXTERNAL MCP server — Render's official hosted MCP server
   (https://mcp.render.com/mcp), spoken to over MCP streamable HTTP with a
   RENDER_API_KEY bearer token. Read-only allowlist only: the agent can
   observe services/deploys/logs, never change the deployment.

At runtime the agent DISCOVERS each server's tool list (tools/list), picks
the tools that fit the user's question, calls them, and returns the answer
plus a tools_used trace proving which server supplied what. If
RENDER_API_KEY is not set, the external server is reported as
"not configured" and the custom tools still answer — nothing crashes.
"""

import asyncio
import os
import re
import sys
from pathlib import Path

RENDER_MCP_URL = os.getenv("RENDER_MCP_URL", "https://mcp.render.com/mcp")
# Read-only allowlist for the external server — write tools (trigger_deploy,
# update_environment_variables, create_*) are never called, even if discovered.
EXTERNAL_ALLOWLIST = {
    "list_workspaces", "list_services", "get_service", "list_deploys",
    "get_deploy", "list_logs", "list_events", "get_metrics",
}
_BACKEND_DIR = Path(__file__).resolve().parent.parent

_SECRET_RE = re.compile(r"(rnd_[A-Za-z0-9]+|Bearer\s+\S+|sk-[A-Za-z0-9_-]+)")


def _redact(text: str) -> str:
    return _SECRET_RE.sub("[redacted]", text or "")


def _result_text(result) -> str:
    parts = []
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            parts.append(text)
    return _redact("\n".join(parts).strip())[:3000]


def plan_tools(question: str, custom_tools: set, external_tools: set) -> list[dict]:
    """Pick tools for this question from the DISCOVERED catalogs only."""
    q = question.lower()
    plan = []

    def add(server, tool, args=None):
        catalog = custom_tools if server == "custom" else external_tools
        if tool in catalog and not any(p["tool"] == tool for p in plan):
            plan.append({"server": server, "tool": tool, "arguments": args or {}})

    wants_history = any(w in q for w in (
        "how many", "history", "past", "previous", "runs", "stats", "statistics",
        "best", "record", "stored", "database", "comparisons", "won", "wins"))
    wants_render = any(w in q for w in (
        "render", "deploy", "deployment", "service", "healthy", "health",
        "live", "server", "logs", "hosted", "online"))
    if "best" in q:
        add("custom", "best_simulation_run")
    if any(w in q for w in ("comparison", "comparisons", "won", "wins", "versus", "vs")):
        add("custom", "comparison_history")
    if wants_history or not wants_render:
        add("custom", "simulation_stats")
    if any(w in q for w in ("list", "recent", "last runs")):
        add("custom", "list_simulation_runs", {"limit": 5})
    if wants_render:
        add("external", "list_services")
    if not plan:  # question matched nothing discovered: safest useful default
        add("custom", "simulation_stats")
    return plan


async def _custom_session():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=[str(_BACKEND_DIR / "mcp_server.py")],
        env={**os.environ},
        cwd=str(_BACKEND_DIR),
    )
    return stdio_client(params), ClientSession


async def run_agent(question: str) -> dict:
    tools_used, sections = [], []
    discovered = {"custom": [], "external": []}
    external_status = "not configured (set RENDER_API_KEY to enable Render MCP)"

    # --- discover + call custom MCP tools (stdio subprocess) ---
    custom_plan = []
    try:
        ctx, ClientSession = await _custom_session()
        async with ctx as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                discovered["custom"] = [t.name for t in (await session.list_tools()).tools]
                # Plan needs the external catalog too; plan custom part now,
                # external part after its discovery below.
                custom_plan = [p for p in plan_tools(question, set(discovered["custom"]), set())
                               if p["server"] == "custom"]
                for step in custom_plan:
                    result = await session.call_tool(step["tool"], step["arguments"])
                    tools_used.append({"server": "custom", "tool": step["tool"]})
                    sections.append(f"[custom MCP · {step['tool']}]\n{_result_text(result)}")
    except Exception as exc:  # custom server failure must not 500 the agent
        sections.append(f"[custom MCP] unavailable: {type(exc).__name__}")

    # --- discover + call external Render MCP tools (streamable HTTP) ---
    api_key = os.getenv("RENDER_API_KEY", "").strip()
    if api_key:
        try:
            from mcp import ClientSession
            from mcp.client.streamable_http import streamablehttp_client

            headers = {"Authorization": f"Bearer {api_key}"}

            def _http_factory(headers=None, timeout=None, auth=None):
                import httpx
                # trust_env=False: ignore proxy env vars (a malformed
                # NO_PROXY entry can break httpx URL parsing).
                return httpx.AsyncClient(headers=headers, timeout=timeout or 30.0,
                                         auth=auth, trust_env=False,
                                         follow_redirects=True)

            async with streamablehttp_client(
                    RENDER_MCP_URL, headers=headers,
                    httpx_client_factory=_http_factory) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    discovered["external"] = [t.name for t in (await session.list_tools()).tools]
                    external_status = "connected"
                    allowed = set(discovered["external"]) & EXTERNAL_ALLOWLIST
                    for step in plan_tools(question, set(), allowed):
                        if step["server"] != "external":
                            continue
                        result = await session.call_tool(step["tool"], step["arguments"])
                        tools_used.append({"server": "external", "tool": step["tool"]})
                        sections.append(f"[external MCP · Render · {step['tool']}]\n{_result_text(result)}")
        except Exception as exc:
            external_status = f"error: {type(exc).__name__}"
            sections.append(f"[external MCP · Render] could not connect ({type(exc).__name__}). "
                            "Check RENDER_API_KEY is a valid Render API key.")
    elif any(w in question.lower() for w in ("render", "deploy", "service", "healthy", "live", "server")):
        sections.append("[external MCP · Render] not configured yet — set the RENDER_API_KEY "
                        "environment variable on the backend and this agent will discover "
                        "and use Render's tools (list_services, list_deploys, ...) at runtime.")

    return {
        "reply": "\n\n".join(sections) or "No MCP tools matched that question.",
        "tools_used": tools_used,
        "tools_discovered": discovered,
        "external_mcp": {"name": "Render (official)", "url": RENDER_MCP_URL,
                         "status": external_status,
                         "allowlist": sorted(EXTERNAL_ALLOWLIST)},
        "custom_mcp": {"name": "TrafficMind custom MCP (SQLite history DB)",
                       "tools": discovered["custom"]},
    }


def ask_agent(question: str) -> dict:
    return asyncio.run(run_agent(question))
