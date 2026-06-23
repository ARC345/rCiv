import pytest

from backend.db.claims_graph import add_claim_node, add_stance_edge, count_stance_edges
from backend.db.graphiti_client import get_graphiti

pytestmark = pytest.mark.integration


async def _graph_up(graphiti) -> bool:
    try:
        await graphiti.driver.execute_query("RETURN 1")
        return True
    except Exception:
        return False


async def test_counts_inbound_supports_and_contradicts_only():
    graphiti = await get_graphiti()
    if not await _graph_up(graphiti):
        pytest.skip("neo4j not running")

    # target X plus three peers pointing at it
    x = await add_claim_node(graphiti, "X target", "empirical", "cse-x", 0.4)
    a = await add_claim_node(graphiti, "A supports X", "empirical", "cse-a", 0.4)
    b = await add_claim_node(graphiti, "B contradicts X", "empirical", "cse-b", 0.4)
    c = await add_claim_node(graphiti, "C supersedes X", "empirical", "cse-c", 0.4)
    assert all([x, a, b, c])

    assert await add_stance_edge(graphiti, a, x, "supports", fact="A supports X")
    assert await add_stance_edge(graphiti, b, x, "contradicts", fact="B contradicts X")
    assert await add_stance_edge(graphiti, c, x, "supersedes", fact="C supersedes X")

    supporting, contradicting = await count_stance_edges(graphiti, x)
    assert supporting == 1
    assert contradicting == 1  # SUPERSEDES is excluded
