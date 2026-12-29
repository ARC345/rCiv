from civilization.constitution.loader import load_constitution
from civilization.hospital.prompts import (
    render_constitution_section,
    render_system_prompt,
)


def test_constitution_section_is_deterministic():
    cfg = load_constitution()
    a = render_constitution_section(cfg)
    b = render_constitution_section(cfg)
    assert a == b
    assert cfg.preamble.strip() in a
    assert "Agent rights:" in a


def test_system_prompt_substitutes_placeholders():
    cfg = load_constitution()
    section = render_constitution_section(cfg)
    prompt = render_system_prompt(cfg.agent_types["researcher"], "cs.AI", section)
    assert "{{ domain }}" not in prompt
    assert "{{ constitution_section }}" not in prompt
    assert "cs.AI" in prompt
    assert "Agent rights:" in prompt
