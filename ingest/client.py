"""HTTP client for the Platform public API — the ingester's only seam to the backend."""

import logging

import httpx

from ingest.config import API_BASE, API_KEY

logger = logging.getLogger(__name__)


class PlatformClient:
    def __init__(
        self, base_url: str = API_BASE, transport=None, api_key: str = API_KEY
    ):
        self._http = httpx.AsyncClient(
            base_url=base_url,
            timeout=30,
            transport=transport,
            headers={"Authorization": f"Bearer {api_key}"} if api_key else None,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def health(self) -> bool:
        try:
            r = await self._http.get("/health", timeout=5)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def source_already_seeded(self, abs_url: str) -> bool:
        """Idempotency check: a source with at least one claim is 'seeded' (spec:
        per-source, all-or-nothing — partial papers are not topped up)."""
        r = await self._http.get("/sources", params={"url": abs_url})
        if r.status_code == 404:
            return False
        r.raise_for_status()
        return r.json()["claim_count"] > 0

    async def submit_claim(
        self, text: str, claim_type: str, source_url: str, source_title: str | None
    ) -> bool:
        payload = {
            "text": text,
            "claim_type": claim_type,
            "source_url": source_url,
            "source_type": "arxiv",
            "source_title": source_title,
        }
        try:
            r = await self._http.post("/claims", json=payload)
            r.raise_for_status()
            return True
        except httpx.HTTPError as e:
            logger.warning("submit_claim failed (%.60s…): %s", text, e)
            return False
