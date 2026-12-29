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


async def test_supports_inbound_contradicts_symmetric():
    graphiti = await get_graphiti()
    if not await _graph_up(graphiti):
        pytest.skip("neo4j not running")

    # X is the node under test
    # a→x SUPPORTS  (inbound supports — must count)
    # b→x CONTRADICTS  (inbound contradicts — must count)
    # c→x SUPERSEDES  (inbound, excluded)
    # x→d CONTRADICTS  (outbound contradicts — must count, symmetric)
    # x→e SUPPORTS  (outbound supports — must NOT count)
    x = await add_claim_node(graphiti, "cse2 X target", "empirical", "cse2-x", 0.4)
    a = await add_claim_node(graphiti, "cse2 A supports X", "empirical", "cse2-a", 0.4)
    b = await add_claim_node(
        graphiti, "cse2 B contradicts X", "empirical", "cse2-b", 0.4
    )
    c = await add_claim_node(
        graphiti, "cse2 C supersedes X", "empirical", "cse2-c", 0.4
    )
    d = await add_claim_node(
        graphiti, "cse2 D contradicted by X", "empirical", "cse2-d", 0.4
    )
    e = await add_claim_node(
        graphiti, "cse2 E supported by X", "empirical", "cse2-e", 0.4
    )
    assert all([x, a, b, c, d, e])

    assert await add_stance_edge(graphiti, a, x, "supports", fact="cse2 A supports X")
    assert await add_stance_edge(
        graphiti, b, x, "contradicts", fact="cse2 B contradicts X"
    )
    assert await add_stance_edge(
        graphiti, c, x, "supersedes", fact="cse2 C supersedes X"
    )
    assert await add_stance_edge(
        graphiti, x, d, "contradicts", fact="cse2 X contradicts D"
    )
    assert await add_stance_edge(graphiti, x, e, "supports", fact="cse2 X supports E")

    supporting, contradicting = await count_stance_edges(graphiti, x)
    assert supporting == 1  # only inbound a→x; outbound x→e excluded
    assert contradicting == 2  # inbound b→x AND outbound x→d
