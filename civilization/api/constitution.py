from fastapi import APIRouter
from civilization.constitution.loader import load_constitution

router = APIRouter(tags=["constitution"])


@router.get("/constitution")
async def get_constitution():
    cfg = load_constitution()
    return {
        "preamble": cfg.preamble,
        "agent_rights": cfg.agent_rights,
        "agent_types": {
            name: {
                "description": at.description,
                "model": at.model.value,
                "tools": at.tools.value,
            }
            for name, at in cfg.agent_types.items()
        },
    }
