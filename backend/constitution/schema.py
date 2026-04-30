from typing import Literal
from pydantic import BaseModel


class ConstitutionNode(BaseModel):
    institution: str
    role: str
    permitted_actions: list[str]
    interaction_protocols: dict[str, str]
    amendment_tier: Literal["auto", "human"]
    custom: str = ""


class AmendmentPatch(BaseModel):
    target_institution: str
    target_field: str | None = None
    patch: list[dict]
    adoption_tier: Literal["auto", "human"]
