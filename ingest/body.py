"""ar5iv body fetch + section-aware parse.

Returns [{section_title, text}] preserving top-level <section class="ltx_section">
boundaries (nested subsections stay inside their parent's text), or None when the
paper has no usable render — caller falls back to abstract-only.
"""

import logging
import re

import httpx
from bs4 import BeautifulSoup

from ingest.config import AR5IV_BASE

logger = logging.getLogger(__name__)

_STRIP_TAGS = (
    "script",
    "style",
    "nav",
    "figure",
    "figcaption",
    "math",
    "table",
    "cite",
)
_STRIP_CLASSES = (
    "ltx_bibliography",
    "ltx_page_footer",
    "ltx_page_header",
    "ltx_authors",
    "ltx_dates",
    "ltx_role_affiliation",
    "ltx_note",
    "ltx_appendix",
    "ltx_acknowledgement",
    "ltx_tag",
)
_HEADING = re.compile(r"^h[1-6]$")


def _clean(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def parse_sections(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(list(_STRIP_TAGS)):
        tag.decompose()
    for cls in _STRIP_CLASSES:
        for el in soup.find_all(class_=cls):
            el.decompose()

    sections = []
    for sec in soup.find_all("section", class_="ltx_section"):
        heading = sec.find(_HEADING)
        title = heading.get_text(" ", strip=True) if heading else "Untitled"
        if heading:
            heading.decompose()  # keep the title out of the body text
        text = _clean(sec.get_text("\n"))
        if text:
            sections.append({"section_title": title, "text": text})
    return sections


async def fetch_sections(http: httpx.AsyncClient, arxiv_id: str) -> list[dict] | None:
    url = f"{AR5IV_BASE}/{arxiv_id}"
    try:
        r = await http.get(url, timeout=30, follow_redirects=True)
        r.raise_for_status()
    except httpx.HTTPError as e:
        logger.warning("ar5iv fetch failed for %s: %s", arxiv_id, e)
        return None
    sections = parse_sections(r.text)
    return sections or None
