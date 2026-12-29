from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel

from civilization.api.auth import require_key
from civilization.db import get_conn
from civilization.platform_client import PlatformClient
from civilization.hospital.service import birth_agent, retire_agent

router = APIRouter(tags=["hospital"], dependencies=[Depends(require_key)])


class BirthRequest(BaseModel):
    type: str
    domain: str
    model: str | None = None


class RetireRequest(BaseModel):
    legacy_summary: str | None = None


@router.post("/hospital/birth", status_code=201)
async def birth(req: BirthRequest, conn=Depends(get_conn)):
    client = PlatformClient()
    try:
        agent_id = await birth_agent(req.type, req.domain, req.model, client, conn=conn)
        return {"agent_id": agent_id}
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:
        raise HTTPException(502, f"birth failed: {e}")
    finally:
        await client.aclose()


@router.post("/hospital/retire/{agent_id}")
async def retire(agent_id: str, req: RetireRequest, conn=Depends(get_conn)):
    client = PlatformClient()
    try:
        await retire_agent(agent_id, req.legacy_summary, client, conn=conn)
        return {"agent_id": agent_id}
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(502, f"retire failed: {e}")
    finally:
        await client.aclose()
