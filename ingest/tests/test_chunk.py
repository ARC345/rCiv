from ingest import chunk


def test_abstract_is_chunk_zero():
    chunks = chunk.build_chunks(
        "The abstract.", [{"section_title": "Intro", "text": "Body."}]
    )
    assert chunks[0] == {"section_title": "Abstract", "text": "The abstract."}
    assert chunks[1]["section_title"] == "Intro"


def test_no_sections_abstract_only():
    chunks = chunk.build_chunks("Only the abstract.", None)
    assert len(chunks) == 1
    assert chunks[0]["section_title"] == "Abstract"


def test_small_sections_pass_through():
    sections = [
        {"section_title": "A", "text": "short"},
        {"section_title": "B", "text": "also short"},
    ]
    chunks = chunk.build_chunks("abs", sections, budget=100)
    assert [c["section_title"] for c in chunks] == ["Abstract", "A", "B"]


def test_oversized_section_split_by_paragraph():
    paras = [f"Paragraph {i} " + "word " * 50 for i in range(10)]  # ~65 tokens each
    sections = [{"section_title": "Long", "text": "\n\n".join(paras)}]
    chunks = chunk.build_chunks("abs", sections, budget=150)
    parts = [c for c in chunks if c["section_title"].startswith("Long (part")]
    assert len(parts) >= 3
    # every split part respects the budget
    assert all(chunk.estimate_tokens(p["text"]) <= 150 for p in parts)
    # no text lost
    rejoined = "\n\n".join(p["text"] for p in parts)
    for i in range(10):
        assert f"Paragraph {i}" in rejoined


def test_single_paragraph_larger_than_budget_still_emitted():
    sections = [{"section_title": "Huge", "text": "word " * 1000}]  # ~1250 tokens
    chunks = chunk.build_chunks("abs", sections, budget=100)
    assert any(c["section_title"].startswith("Huge") for c in chunks)
