"""Civ-side configuration. The civilization is a Platform *client* — it must never
import backend.*; all settings come from the environment / .env."""

import os
from dotenv import load_dotenv

load_dotenv()

PLATFORM_URL = os.getenv("PLATFORM_URL", "http://localhost:8000")
CIV_POSTGRES_DSN = os.getenv(
    "CIV_POSTGRES_DSN", "postgresql://ras:password@localhost:5432/rciv_civ"
)
CIV_PORT = int(os.getenv("CIV_PORT", "8100"))
