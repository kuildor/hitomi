"""Configuration for the local development server."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SEED_DIR = BASE_DIR / "seed"
STATIC_DIR = BASE_DIR / "static"
LOGS_DIR = BASE_DIR / "logs"
REQUESTS_LOG = LOGS_DIR / "requests.jsonl"
SESSIONS_LOG = LOGS_DIR / "sessions.json"
ASSETS_STATE_LOG = LOGS_DIR / "assets_setup.json"

DEFAULT_PKG_PATH = Path(
    os.getenv(
        "HITOMI_PKG",
        str(
            BASE_DIR.parent
            / "Runtime"
            / "common"
            / "fullgame_temp.packagedefinition"
            / "2A247F1062907D0772723DC39FD64A36.pc_package"
        ),
    )
)
EXTRACT_ASSETS_ENV = os.getenv("HITOMI_EXTRACT_ASSETS", "").strip().lower()

SERVER_HOST = os.getenv("HITOMI_HOST", "127.0.0.1")
SERVER_PORT = int(os.getenv("HITOMI_PORT", "8080"))
SERVER_MODE = os.getenv("HITOMI_MODE", "logger").lower()
