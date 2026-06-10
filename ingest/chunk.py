"""Sections → extraction chunks under a token budget. Abstract is always chunk 0."""

from ingest.config import CHUNK_TOKEN_BUDGET


def estimate_tokens(text: str) -> int:
    return len(text) // 4  # ~4 chars/token heuristic — only used for budgeting


def _split_oversized(title: str, text: str, budget: int) -> list[dict]:
    chunks: list[dict] = []
    buf: list[str] = []
    buf_tokens = 0
    part = 1
    for para in text.split("\n\n"):
        para_tokens = estimate_tokens(para)
        if buf and buf_tokens + para_tokens > budget:
            chunks.append(
                {"section_title": f"{title} (part {part})", "text": "\n\n".join(buf)}
            )
            buf, buf_tokens, part = [], 0, part + 1
        # a single paragraph over budget is emitted as its own oversized chunk
        buf.append(para)
        buf_tokens += para_tokens
    if buf:
        chunks.append(
            {"section_title": f"{title} (part {part})", "text": "\n\n".join(buf)}
        )
    return chunks


def build_chunks(
    abstract: str, sections: list[dict] | None, budget: int = CHUNK_TOKEN_BUDGET
) -> list[dict]:
    chunks = [{"section_title": "Abstract", "text": abstract}]
    for sec in sections or []:
        if estimate_tokens(sec["text"]) <= budget:
            chunks.append(dict(sec))
        else:
            chunks.extend(_split_oversized(sec["section_title"], sec["text"], budget))
    return chunks
