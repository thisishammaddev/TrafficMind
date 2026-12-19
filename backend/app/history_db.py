"""Local SQLite history database for TrafficMind.

Every simulation run and every Baseline-vs-TrafficMind comparison is stored
here, so the custom MCP server (backend/mcp_server.py) can answer questions
about past runs from a real local database — not just the live in-memory
simulation. Path: TRAFFICMIND_HISTORY_DB env var, else
backend/trafficmind_history.db next to this package.
"""

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

_DEFAULT = Path(__file__).resolve().parent.parent / "trafficmind_history.db"


def db_path() -> str:
    return os.getenv("TRAFFICMIND_HISTORY_DB") or str(_DEFAULT)


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS simulation_runs (
            sim_id TEXT PRIMARY KEY, mode TEXT, demand INTEGER, rush_hour INTEGER,
            tick INTEGER, vehicles_completed INTEGER, total_waiting INTEGER,
            max_queue INTEGER, avg_wait_seconds REAL, emergency_passed INTEGER,
            emergency_wait_seconds REAL, updated_at TEXT)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS comparisons (
            id INTEGER PRIMARY KEY AUTOINCREMENT, demand INTEGER, rush_hour INTEGER,
            ticks INTEGER, baseline_avg_wait REAL, trafficmind_avg_wait REAL,
            baseline_ambulance_wait REAL, trafficmind_ambulance_wait REAL,
            winner TEXT, created_at TEXT)"""
    )
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record_state(state: dict) -> None:
    """Upsert one simulation snapshot. Best-effort: never break the API."""
    try:
        m = state.get("metrics", {})
        with _connect() as conn:
            conn.execute(
                """INSERT INTO simulation_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(sim_id) DO UPDATE SET tick=excluded.tick,
                   vehicles_completed=excluded.vehicles_completed,
                   total_waiting=excluded.total_waiting, max_queue=excluded.max_queue,
                   avg_wait_seconds=excluded.avg_wait_seconds,
                   emergency_passed=excluded.emergency_passed,
                   emergency_wait_seconds=excluded.emergency_wait_seconds,
                   updated_at=excluded.updated_at""",
                (
                    state.get("id"), state.get("mode"), state.get("demand"),
                    int(bool(state.get("rush_hour"))), state.get("tick", 0),
                    m.get("vehicles_completed", 0), m.get("total_waiting", 0),
                    m.get("max_queue", 0), m.get("avg_wait_seconds", 0),
                    m.get("emergency_passed", 0), m.get("emergency_wait_seconds", 0),
                    _now(),
                ),
            )
    except Exception:
        pass


def record_comparison(result: dict, demand: int, rush_hour: bool, ticks: int) -> None:
    try:
        base = result.get("baseline", {}).get("final", {})
        tm = result.get("trafficmind", {}).get("final", {})
        bw, tw = float(base.get("avg_wait_seconds") or 0), float(tm.get("avg_wait_seconds") or 0)
        winner = "trafficmind" if tw < bw else "baseline" if bw < tw else "tie"
        with _connect() as conn:
            conn.execute(
                "INSERT INTO comparisons (demand,rush_hour,ticks,baseline_avg_wait,"
                "trafficmind_avg_wait,baseline_ambulance_wait,trafficmind_ambulance_wait,"
                "winner,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (demand, int(bool(rush_hour)), ticks, bw, tw,
                 base.get("emergency_wait_seconds", 0), tm.get("emergency_wait_seconds", 0),
                 winner, _now()),
            )
    except Exception:
        pass


def list_runs(limit: int = 10) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM simulation_runs ORDER BY updated_at DESC LIMIT ?",
            (max(1, min(int(limit), 50)),),
        ).fetchall()
    return [dict(r) for r in rows]


def run_stats() -> dict:
    with _connect() as conn:
        row = conn.execute(
            """SELECT COUNT(*) runs, COALESCE(SUM(vehicles_completed),0) cars,
               COALESCE(AVG(avg_wait_seconds),0) avg_wait,
               COALESCE(SUM(emergency_passed),0) ambulances,
               SUM(CASE WHEN mode='trafficmind' THEN 1 ELSE 0 END) smart_runs,
               SUM(CASE WHEN mode='baseline' THEN 1 ELSE 0 END) baseline_runs
               FROM simulation_runs"""
        ).fetchone()
        comp = conn.execute(
            "SELECT COUNT(*) n, SUM(CASE WHEN winner='trafficmind' THEN 1 ELSE 0 END) wins "
            "FROM comparisons"
        ).fetchone()
    return {**dict(row), "comparisons": comp["n"], "comparison_wins": comp["wins"] or 0}


def best_run() -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM simulation_runs WHERE tick>0 ORDER BY avg_wait_seconds ASC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def list_comparisons(limit: int = 10) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM comparisons ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 50)),),
        ).fetchall()
    return [dict(r) for r in rows]
