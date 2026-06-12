"""arXiv discovery via the official Atom API.

The `arxiv` package handles pagination and politeness pacing; we sort by
submission date (newest first) — "most recent N in category" is the M2 seed set.
"""

import logging
import re

import arxiv

from ingest.config import ARXIV_DELAY_SECONDS

logger = logging.getLogger(__name__)

_VERSION_SUFFIX = re.compile(r"v\d+$")


def _base_id(short_id: str) -> str:
    return _VERSION_SUFFIX.sub("", short_id)


def discover(domain: str, count: int, client=None) -> list[dict]:
    client = client or arxiv.Client(
        page_size=100, delay_seconds=ARXIV_DELAY_SECONDS, num_retries=5
    )
    search = arxiv.Search(
        query=f"cat:{domain}",
        max_results=count,
        sort_by=arxiv.SortCriterion.SubmittedDate,
    )
    papers = []
    for result in client.results(search):
        arxiv_id = _base_id(result.get_short_id())
        papers.append(
            {
                "arxiv_id": arxiv_id,
                "title": result.title,
                "authors": [a.name for a in result.authors],
                "abstract": result.summary,
                "abs_url": f"https://arxiv.org/abs/{arxiv_id}",
                "date": result.published.date().isoformat()
                if result.published
                else None,
            }
        )
    logger.info("discovered %d papers for cat:%s", len(papers), domain)
    return papers
