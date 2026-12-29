import pytest
from pydantic import ValidationError
from civilization.constitution.schema import (
    AgentTypeConfig,
    AmendmentClass,
    AmendableField,
)


def test_field_carries_value_and_amendment_class():
    f = AmendableField[str](value="x", amendment_class="operational")
    assert f.value == "x"
    assert f.amendment_class == AmendmentClass.operational


def test_agent_type_config_parses():
    cfg = AgentTypeConfig(
        name="researcher",
        description="d",
        model={
            "value": "groq/llama-3.3-70b-versatile",
            "amendment_class": "operational",
        },
        system_prompt={"value": "p {{ domain }}", "amendment_class": "operational"},
        tools={"value": ["submit_claim"], "amendment_class": "operational"},
    )
    assert cfg.model.value == "groq/llama-3.3-70b-versatile"
    assert cfg.tools.value == ["submit_claim"]


def test_unknown_amendment_class_rejected():
    with pytest.raises(ValidationError):
        AmendableField[str](value="x", amendment_class="bogus")
