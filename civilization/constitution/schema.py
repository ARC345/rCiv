from enum import Enum
from typing import Generic, TypeVar
from pydantic import BaseModel

T = TypeVar("T")


class AmendmentClass(str, Enum):
    structural = "structural"
    operational = "operational"


class Field(BaseModel, Generic[T]):
    value: T
    amendment_class: AmendmentClass


class ToolConfig(BaseModel):
    method: str
    endpoint: str
    description: str


class AgentTypeConfig(BaseModel):
    name: str
    description: str
    model: Field[str]
    system_prompt: Field[str]
    tools: Field[list[str]]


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
