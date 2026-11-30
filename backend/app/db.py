import os

URL = os.getenv("DATABASE_URL") or "sqlite:///./trafficmind.db"


def checkpointer():
    """LangGraph checkpointer: SQLite by default, Postgres if DATABASE_URL set."""
    try:
        if URL.startswith("sqlite"):
            from langgraph.checkpoint.sqlite import SqliteSaver
            import sqlite3

            path = URL.replace("sqlite:///", "") or "./trafficmind.db"
            return SqliteSaver(sqlite3.connect(path, check_same_thread=False))
        from langgraph.checkpoint.postgres import PostgresSaver

        return PostgresSaver.from_conn_string(URL.replace("postgresql+psycopg://", "postgresql://"))
    except Exception:
        return None
