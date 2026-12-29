"""Production settings and the readiness check."""

from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from backend.config import Settings
from backend.main import app

GOOD = {
    "environment": "production",
    "postgres_dsn": "postgresql://ras:s3cret@db/ras",
    "neo4j_password": "s3cret",
    "gemini_api_key": "g",
    "deepseek_api_key": "d",
    "llm_model": "deepseek/deepseek-chat",
    "merge_confirm_model": "deepseek/deepseek-v4-pro",
    "webhook_allow_private": False,
}


def _settings(**changes):
    defaults = {"omniroute_url": "", "omniroute_api_key": ""}
    return Settings(_env_file=None, **{**GOOD, **defaults, **changes})


def test_complete_production_settings_are_accepted():
    assert _settings().environment == "production"


@pytest.mark.parametrize(
    "changes,message",
    [
        ({"postgres_dsn": "postgresql://ras:password@db/ras"}, "POSTGRES_DSN"),
        ({"neo4j_password": "password"}, "NEO4J_PASSWORD"),
        ({"gemini_api_key": ""}, "GEMINI_API_KEY"),
        ({"deepseek_api_key": ""}, "DEEPSEEK_API_KEY"),
        ({"merge_confirm_model": "omniroute/x"}, "OMNIROUTE_API_KEY"),
        (
            {
                "merge_confirm_model": "omniroute/x",
                "omniroute_api_key": "k",
                "omniroute_url": "http://gateway",
            },
            "https OMNIROUTE_URL",
        ),
        ({"webhook_allow_private": True}, "WEBHOOK_ALLOW_PRIVATE"),
    ],
)
def test_unsafe_production_settings_are_rejected(changes, message):
    with pytest.raises(ValidationError, match=message) as e:
        _settings(**changes)
    assert "s3cret" not in str(e.value)
    assert _settings(**changes, environment="development")


async def _ready():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        return await c.get("/ready")


@pytest.mark.parametrize("down", [None, "postgres", "neo4j", "worker"])
async def test_ready_reports_each_dependency(down):
    def check(name):
        if name == down:
            return AsyncMock(side_effect=OSError("down"), __name__=name)
        return AsyncMock(return_value=True, __name__=name)

    with (
        patch("backend.main._check_postgres", new=check("postgres")),
        patch("backend.main._check_neo4j", new=check("neo4j")),
        patch("backend.main._check_worker", new=check("worker")),
    ):
        r = await _ready()
    assert r.status_code == (503 if down else 200)
    assert r.json() == {n: n != down for n in ("postgres", "neo4j", "worker")}
