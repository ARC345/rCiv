from enum import Enum
from typing import Generic, TypeVar
from pydantic import BaseModel

T = TypeVar("T")


class AmendmentClass(str, Enum):
    structural = "structural"
    operational = "operational"


class AmendableField(BaseModel, Generic[T]):
    """A constitution value tagged with the amendment class that governs changing it.

    Named to avoid shadowing ``pydantic.Field``.
    """

    value: T
    amendment_class: AmendmentClass


class ToolConfig(BaseModel):
    method: str
    endpoint: str
    description: str


class AgentTypeConfig(BaseModel):
    name: str
    description: str
    model: AmendableField[str]
    system_prompt: AmendableField[str]
    tools: AmendableField[list[str]]


class AmendmentClassConfig(BaseModel):
    min_confidence: float
    requires_adversarial: bool
    requires_human_approval: bool


class ConstitutionConfig(BaseModel):
    preamble: str
    agent_rights: list[str]
    amendment_classes: dict[str, AmendmentClassConfig]
    agent_types: dict[str, AgentTypeConfig]
    tools: dict[str, ToolConfig]
