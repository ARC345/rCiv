"""HTTP client for the Platform API — the civ's only seam to the backend."""

import httpx
from civilization.config import PLATFORM_API_KEY, PLATFORM_URL


class PlatformClient:
    def __init__(
        self,
        base_url: str = PLATFORM_URL,
        transport=None,
        api_key: str = PLATFORM_API_KEY,
    ):
        self._http = httpx.AsyncClient(
            base_url=base_url,
            timeout=30,
            transport=transport,
            headers={"Authorization": f"Bearer {api_key}"} if api_key else None,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def write_agent_identity(self, agent_id, type, domain, model) -> str:
        r = await self._http.post(
            "/civilization/agents",
            json={
                "agent_id": agent_id,
                "type": type,
                "domain": domain,
                "model": model,
            },
        )
        r.raise_for_status()
        return r.json()["node_uuid"]

    async def retire_agent_identity(self, node_uuid, legacy_summary=None) -> None:
        r = await self._http.post(
            f"/civilization/agents/{node_uuid}/retire",
            json={"legacy_summary": legacy_summary},
        )
        r.raise_for_status()
