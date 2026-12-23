"""Run the agent on this laptop: `.venv/bin/python dev.py`, then open http://localhost:8787

Reads only the four values it needs from the main repo's local files. Nothing is copied.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "src"))

WANTED = {
    HERE.parent / "backend" / ".env": ("GEMINI_API_KEY",),
    HERE.parent / "frontend" / ".env.local": ("MYRO_TEST_EMAIL", "MYRO_TEST_PASSWORD"),
}


def local_env() -> dict[str, str]:
    env = {"AGENT_ENV": "dev", "AGENT_DB": str(HERE / "journal.db"), "AGENT_ORIGINS": "http://localhost:3000"}
    for path, names in WANTED.items():
        for line in path.read_text().splitlines() if path.exists() else ():
            name, _, value = line.partition("=")
            if name in names:
                env[name] = value.strip().strip("\"'")
    return env | {k: v for k, v in os.environ.items() if k.startswith(("AGENT_", "MYRO_"))}


if __name__ == "__main__":
    from career_agent.server import create_app

    uvicorn.run(create_app(local_env()), host="127.0.0.1", port=int(os.environ.get("PORT", "8787")))
