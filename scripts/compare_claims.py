"""
Re-extract claims from a paper that already has claims in the DB and compare.

Usage:
    pixi run python scripts/compare_claims.py [paper_id]

If no paper_id is given, picks the first paper with claims_extracted=TRUE.
"""
import asyncio
import sys
import difflib

import psycopg_pool
from backend.config import settings
from backend.agents.claim_extractor import ClaimExtractorAgent
from backend.scoring.ranking import cosine_similarity


async def main(paper_id: str | None = None) -> None:
    pool = psycopg_pool.AsyncConnectionPool(settings.postgres_dsn, open=False)
    await pool.open()

    async with pool.connection() as conn:
        if paper_id:
            row = await (await conn.execute(
                "SELECT id, title, hypothesis, methodology, findings, domain "
                "FROM papers WHERE id = %s",
                (paper_id,),
            )).fetchone()
        else:
            row = await (await conn.execute(
                "SELECT id, title, hypothesis, methodology, findings, domain "
                "FROM papers WHERE claims_extracted = TRUE LIMIT 1",
            )).fetchone()

    if row is None:
        print("No paper found with claims already extracted.")
        await pool.close()
        return

    pid, title, hypothesis, methodology, findings, domain = row
    print(f"\nPaper: {title}")
    print(f"ID:    {pid}\n")

    # --- existing claims from DB ---
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            "SELECT text, claim_type, confidence_score FROM claims "
            "WHERE paper_id = %s ORDER BY confidence_score DESC",
            (pid,),
        )).fetchall()

    stored = [{"text": r[0], "type": r[1], "score": r[2]} for r in rows]

    # --- fresh extraction ---
    agent = ClaimExtractorAgent()
    fresh = await agent.run(
        paper_id=str(pid),
        title=title,
        hypothesis=hypothesis,
        methodology=methodology,
        findings=findings,
        domain=domain,
    )

    await pool.close()

    # --- report ---
    stored_texts = [c["text"] for c in stored]
    fresh_texts  = [c["text"] for c in fresh]

    print(f"{'='*70}")
    print(f"  Stored claims : {len(stored)}")
    print(f"  Fresh claims  : {len(fresh)}")
    print(f"{'='*70}\n")

    # Exact matches
    exact_matches = set(stored_texts) & set(fresh_texts)
    print(f"--- Exact matches ({len(exact_matches)}) ---")
    for t in sorted(exact_matches):
        print(f"  ✓ {t}")

    # In stored but not in fresh
    only_stored = [c for c in stored if c["text"] not in set(fresh_texts)]
    print(f"\n--- Only in stored ({len(only_stored)}) ---")
    for c in only_stored:
        print(f"  - [{c['type']}] {c['text']}")

    # In fresh but not in stored
    only_fresh = [c for c in fresh if c["text"] not in set(stored_texts)]
    print(f"\n--- Only in fresh extraction ({len(only_fresh)}) ---")
    for c in only_fresh:
        print(f"  + [{c['type']}] {c['text']}")

    # Near-duplicate detection (similarity > 0.7)
    print(f"\n--- Near-duplicates (stored ↔ fresh, similarity > 0.70) ---")
    found_any = False
    for s in only_stored:
        for f in only_fresh:
            ratio = difflib.SequenceMatcher(None, s["text"], f["text"]).ratio()
            if ratio > 0.70:
                found_any = True
                print(f"  {ratio:.2f}  stored : {s['text']}")
                print(f"        fresh  : {f['text']}\n")
    if not found_any:
        print("  (none)")

    print()


if __name__ == "__main__":
    pid = sys.argv[1] if len(sys.argv) > 1 else None
    asyncio.run(main(pid))
