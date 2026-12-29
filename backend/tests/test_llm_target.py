"""The platform and the seed tool have separate copies of this rule: test both."""

import pytest

from backend.agents import base
from ingest import extract


@pytest.fixture(params=["platform", "seed tool"])
def target(request, monkeypatch):
    if request.param == "platform":
        monkeypatch.setattr(base.settings, "omniroute_url", "https://gw.example/")
        monkeypatch.setattr(base.settings, "omniroute_api_key", "k1")
        return base.llm_target
    monkeypatch.setattr(extract, "OMNIROUTE_URL", "https://gw.example/")
    monkeypatch.setattr(extract, "OMNIROUTE_API_KEY", "k1")
    return extract._llm_target


def test_omniroute_model_goes_to_the_gateway(target):
    assert target("omniroute/groq/openai/gpt-oss-120b") == {
        "model": "openai/groq/openai/gpt-oss-120b",
        "api_base": "https://gw.example/v1",
        "api_key": "k1",
    }


def test_other_models_do_not_get_the_gateway_key(target):
    assert target("gemini/gemini-2.5-flash") == {"model": "gemini/gemini-2.5-flash"}
