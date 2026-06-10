"""M2 seed orchestrator + CLI — the degenerate single-agent Lab.

Per paper: idempotency check → ar5iv body (fallback: abstract-only) → chunk →
extract → POST /claims. All dedup (in-paper and cross-paper) is the Platform
resolver's job — this tool deliberately submits duplicates.

Run: pixi run seed -- --domain cs.AI --count 500
"""

import argparse
import asyncio
import logging
from dataclasses import dataclass

import httpx

from ingest import arxiv as discovery
from ingest import body, chunk, extract
from ingest.client import PlatformClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


@dataclass
class RunSummary:
    papers_seeded: int = 0
    papers_skipped: int = 0
    papers_abstract_only: int = 0
    papers_failed: int = 0
    claims_submitted: int = 0
    claims_failed: int = 0


async def seed_paper(
    paper: dict, client: PlatformClient, http: httpx.AsyncClient, summary: RunSummary
) -> None:
    if await client.source_already_seeded(paper["abs_url"]):
        logger.info("SKIP (already seeded): %s", paper["arxiv_id"])
        summary.papers_skipped += 1
        return

    sections = await body.fetch_sections(http, paper["arxiv_id"])
    if sections is None:
        summary.papers_abstract_only += 1
        logger.info("abstract-only fallback: %s", paper["arxiv_id"])

    submitted = failed = 0
    for ch in chunk.build_chunks(paper["abstract"], sections):
        for cl in await extract.extract_claims(ch["text"], paper["title"]):
            ok = await client.submit_claim(
                text=cl["text"],
                claim_type=cl["claim_type"],
                source_url=paper["abs_url"],
                source_title=paper["title"],
            )
            submitted += ok
            failed += not ok

    summary.claims_submitted += submitted
    summary.claims_failed += failed
    if submitted:
        summary.papers_seeded += 1
    else:
        summary.papers_failed += 1
        logger.warning("no claims submitted for %s", paper["arxiv_id"])


async def run(
    domain: str,
    count: int,
    client: PlatformClient | None = None,
    http: httpx.AsyncClient | None = None,
) -> RunSummary:
    summary = RunSummary()
    client = client or PlatformClient()
    http = http or httpx.AsyncClient()
    try:
        if not await client.health():
            raise SystemExit("Platform API not reachable — is `pixi run dev` running?")
        papers = discovery.discover(domain, count)
        for i, paper in enumerate(papers, 1):
            logger.info(
                "[%d/%d] %s — %.70s", i, len(papers), paper["arxiv_id"], paper["title"]
            )
            try:
                await seed_paper(paper, client, http, summary)
            except Exception as e:
                summary.papers_failed += 1
                logger.error("paper %s failed: %s", paper["arxiv_id"], e)
    finally:
        await client.aclose()
        await http.aclose()
    logger.info(
        "DONE — papers: seeded=%d skipped=%d abstract_only=%d failed=%d | "
        "claims: submitted=%d failed=%d",
        summary.papers_seeded,
        summary.papers_skipped,
        summary.papers_abstract_only,
        summary.papers_failed,
        summary.claims_submitted,
        summary.claims_failed,
    )
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description="Seed the Platform with arXiv claims.")
    p.add_argument("--domain", default="cs.AI", help="arXiv category, e.g. cs.AI")
    p.add_argument("--count", type=int, default=500, help="number of papers")
    args = p.parse_args()
    asyncio.run(run(args.domain, args.count))


if __name__ == "__main__":
    main()
