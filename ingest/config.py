"""Ingest-side configuration.

The ingester is a Platform *client* (a degenerate single-agent Lab) — it must
never import backend.*; all settings come from the environment / .env.
"""

import os

from dotenv import load_dotenv

load_dotenv()

API_BASE = os.getenv("INGEST_API_BASE", "http://localhost:8000")
API_KEY = os.getenv("PLATFORM_API_KEY", "")  # contributor role
LLM_MODEL = os.getenv("INGEST_LLM_MODEL", "deepseek/deepseek-chat")
OMNIROUTE_URL = os.getenv("OMNIROUTE_URL", "")
OMNIROUTE_API_KEY = os.getenv("OMNIROUTE_API_KEY", "")
CHUNK_TOKEN_BUDGET = int(os.getenv("INGEST_CHUNK_TOKEN_BUDGET", "1800"))

AR5IV_BASE = "https://ar5iv.labs.arxiv.org/html"
ARXIV_DELAY_SECONDS = 3.0  # arXiv API politeness pacing
