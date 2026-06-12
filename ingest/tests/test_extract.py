import json

from ingest import extract


class _Msg:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Msg(content)


class _Resp:
    def __init__(self, content):
        self.choices = [_Choice(content)]


def _stub_acompletion(responses):
    """Return an async stub cycling through canned response payloads.

    Each item is either a string (LLM content) or an Exception to raise.
    """
    calls = []

    async def stub(**kwargs):
        calls.append(kwargs)
        item = responses[min(len(calls) - 1, len(responses) - 1)]
        if isinstance(item, Exception):
            raise item
        return _Resp(item)

    stub.calls = calls
    return stub


VALID = json.dumps(
    [
        {
            "text": "The Transformer achieves 28.4 BLEU on WMT14 EN-DE",
            "claim_type": "empirical",
        },
        {
            "text": "Self-attention replaces recurrence entirely",
            "claim_type": "methodological",
        },
    ]
)


async def test_extracts_valid_claims(monkeypatch):
    monkeypatch.setattr(extract, "acompletion", _stub_acompletion([VALID]))
    claims = await extract.extract_claims("some chunk", "Attention Is All You Need")
    assert len(claims) == 2
    assert claims[0]["claim_type"] == "empirical"
    assert claims[1]["text"].startswith("Self-attention")


async def test_strips_markdown_fences(monkeypatch):
    monkeypatch.setattr(
        extract, "acompletion", _stub_acompletion([f"```json\n{VALID}\n```"])
    )
    claims = await extract.extract_claims("chunk", "title")
    assert len(claims) == 2


async def test_drops_malformed_entries_keeps_valid(monkeypatch):
    mixed = json.dumps(
        [
            {"text": "Valid claim", "claim_type": "conceptual"},
            {"text": "", "claim_type": "empirical"},  # empty text
            {"text": "Bad type", "claim_type": "speculative"},  # invalid type
            {"claim_type": "empirical"},  # missing text
            "not a dict",
        ]
    )
    monkeypatch.setattr(extract, "acompletion", _stub_acompletion([mixed]))
    claims = await extract.extract_claims("chunk", "title")
    assert claims == [{"text": "Valid claim", "claim_type": "conceptual"}]


async def test_unparseable_retries_once_then_empty(monkeypatch):
    stub = _stub_acompletion(["not json at all", "still not json"])
    monkeypatch.setattr(extract, "acompletion", stub)
    claims = await extract.extract_claims("chunk", "title")
    assert claims == []
    assert len(stub.calls) == 2


async def test_llm_error_then_success_recovers(monkeypatch):
    stub = _stub_acompletion([RuntimeError("rate limited"), VALID])
    monkeypatch.setattr(extract, "acompletion", stub)
    claims = await extract.extract_claims("chunk", "title")
    assert len(claims) == 2
    assert len(stub.calls) == 2


async def test_empty_array_is_valid_no_retry(monkeypatch):
    stub = _stub_acompletion(["[]"])
    monkeypatch.setattr(extract, "acompletion", stub)
    claims = await extract.extract_claims("chunk", "title")
    assert claims == []
    assert len(stub.calls) == 1
