from pathlib import Path

try:
    from dotenv import load_dotenv

    # backend/.env (next to requirements.txt), then project-root .env
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    load_dotenv(Path(__file__).resolve().parent.parent.parent / ".env")
except Exception:
    pass
