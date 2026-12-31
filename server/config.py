"""Configuration for the local development server."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SEED_DIR = BASE_DIR / "seed"
STATIC_DIR = BASE_DIR / "static"
LOGS_DIR = BASE_DIR / "logs"
REQUESTS_LOG = LOGS_DIR / "requests.jsonl"

SERVER_HOST = os.getenv("HITOMI_HOST", "127.0.0.1")
SERVER_PORT = int(os.getenv("HITOMI_PORT", "8080"))
SERVER_MODE = os.getenv("HITOMI_MODE", "logger").lower()
