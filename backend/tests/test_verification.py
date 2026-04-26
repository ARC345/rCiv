import pytest
from unittest.mock import AsyncMock, patch

from backend.verification import run_verification


async def test_verification_runs_and_completes():
    """Verify the full orchestration flow with mocked agents and scoring."""
    peer_mock = {"verdict": "accept", "confidence_delta": 0.15, "reasoning": "Good."}
    adv_mock = {
        "challenges": ["Minor gap"],
        "confidence_delta": -0.05,
        "reasoning": "Ok.",
    }

    with (
        patch("backend.verification.PeerReviewAgent") as MockPeer,
        patch("backend.verification.AdversarialAgent") as MockAdv,
        patch(
            "backend.verification.update_confidence", new=AsyncMock(return_value=0.6)
        ) as mock_conf,
        patch(
            "backend.verification.assign_tags",
            new=AsyncMock(return_value=("preliminary", ["preliminary"])),
        ) as mock_tags,
        patch(
            "backend.verification._fetch_paper",
            new=AsyncMock(
                return_value={
                    "title": "T",
                    "hypothesis": "H",
                    "methodology": "M",
                    "findings": "F",
                    "domain": "d",
                }
            ),
        ),
        patch(
            "backend.verification._create_job", new=AsyncMock(return_value="job-123")
        ),
        patch("backend.verification._complete_job", new=AsyncMock()) as mock_complete,
        patch("backend.verification._fail_job", new=AsyncMock()) as mock_fail,
    ):
        MockPeer.return_value.run = AsyncMock(return_value=peer_mock)
        MockAdv.return_value.run = AsyncMock(return_value=adv_mock)

        await run_verification("paper-123")

    mock_conf.assert_called_once_with("paper-123", pytest.approx(0.1, abs=1e-9))
    mock_tags.assert_called_once_with("paper-123", 0.6)
    mock_complete.assert_called_once()
    mock_fail.assert_not_called()


async def test_verification_handles_missing_paper():
    with (
        patch("backend.verification._fetch_paper", new=AsyncMock(return_value=None)),
        patch(
            "backend.verification._create_job", new=AsyncMock(return_value="job-456")
        ),
        patch("backend.verification._fail_job", new=AsyncMock()) as mock_fail,
    ):
        await run_verification("nonexistent-paper")

    mock_fail.assert_called_once()


async def test_verification_handles_agent_failure():
    with (
        patch("backend.verification.PeerReviewAgent") as MockPeer,
        patch("backend.verification.AdversarialAgent") as MockAdv,
        patch(
            "backend.verification._fetch_paper",
            new=AsyncMock(
                return_value={
                    "title": "T",
                    "hypothesis": "H",
                    "methodology": "M",
                    "findings": "F",
                    "domain": "d",
                }
            ),
        ),
        patch(
            "backend.verification._create_job", new=AsyncMock(return_value="job-789")
        ),
        patch("backend.verification._fail_job", new=AsyncMock()) as mock_fail,
    ):
        MockPeer.return_value.run = AsyncMock(side_effect=Exception("LLM timeout"))
        MockAdv.return_value.run = AsyncMock(
            return_value={"challenges": [], "confidence_delta": -0.05, "reasoning": ""}
        )

        await run_verification("paper-fail")

    mock_fail.assert_called_once()


@pytest.mark.asyncio
async def test_enqueue_extraction_creates_job(db_conn):
    from backend.worker import enqueue_extraction

    result = await db_conn.execute(
        """INSERT INTO papers (title, hypothesis, methodology, findings, domain)
           VALUES ('Test', 'H', 'M', 'F', 'cs.AI') RETURNING id""",
    )
    row = await result.fetchone()
    paper_id = str(row[0])
    await db_conn.commit()

    await enqueue_extraction(paper_id)

    result = await db_conn.execute(
        "SELECT job_type FROM jobs WHERE paper_id = %s AND job_type = 'extract_claims'",
        (paper_id,),
    )
    row = await result.fetchone()
    assert row is not None
    assert row[0] == "extract_claims"
