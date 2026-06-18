from civilization.constitution.schema import ConstitutionConfig, AgentTypeConfig


def render_constitution_section(config: ConstitutionConfig) -> str:
    """Deterministic summary slotted into every newborn prompt. No LLM call."""
    rights = "\n".join(f"- {r}" for r in config.agent_rights)
    return f"{config.preamble.strip()}\nAgent rights:\n{rights}"


def render_system_prompt(agent_type: AgentTypeConfig, domain: str, section: str) -> str:
    return (
        agent_type.system_prompt.value
        .replace("{{ domain }}", domain)
        .replace("{{ constitution_section }}", section)
    )
