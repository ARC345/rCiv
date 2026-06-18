from pathlib import Path
import yaml
from pydantic import ValidationError
from civilization.constitution.schema import (
    ConstitutionConfig, AgentTypeConfig, ToolConfig,
)

_DEFAULT_ROOT = Path(__file__).parent


class ConstitutionError(Exception):
    """Raised when the Constitution is missing, malformed, or internally inconsistent."""


def load_constitution(root: Path | None = None) -> ConstitutionConfig:
    root = root or _DEFAULT_ROOT
    try:
        base = yaml.safe_load((root / "constitution.yaml").read_text())
        tools_raw = yaml.safe_load((root / "tools.yaml").read_text())["tools"]
        agent_types = {}
        for path in sorted((root / "agent_types").glob("*.yaml")):
            data = yaml.safe_load(path.read_text())
            agent_types[data["name"]] = data
    except (FileNotFoundError, KeyError, yaml.YAMLError) as e:
        raise ConstitutionError(f"failed to read constitution: {e}") from e

    try:
        cfg = ConstitutionConfig(
            preamble=base["preamble"],
            agent_rights=base["agent_rights"],
            amendment_classes=base["amendment_classes"],
            agent_types={k: AgentTypeConfig(**v) for k, v in agent_types.items()},
            tools={k: ToolConfig(**v) for k, v in tools_raw.items()},
        )
    except (ValidationError, KeyError) as e:
        raise ConstitutionError(f"invalid constitution shape: {e}") from e

    # cross-file integrity: every referenced tool must exist
    for name, at in cfg.agent_types.items():
        for tool in at.tools.value:
            if tool not in cfg.tools:
                raise ConstitutionError(
                    f"agent type '{name}' references unknown tool '{tool}'"
                )
    return cfg
