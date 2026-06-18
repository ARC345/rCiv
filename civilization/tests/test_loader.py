import pytest
from civilization.constitution.loader import load_constitution, ConstitutionError


def test_load_real_constitution():
    cfg = load_constitution()
    assert {"researcher", "reviewer", "adversarial"} <= set(cfg.agent_types)
    # every tool referenced by an agent type exists in tools.yaml
    for at in cfg.agent_types.values():
        for tool in at.tools.value:
            assert tool in cfg.tools


def test_missing_tool_reference_raises(tmp_path):
    # an agent type referencing an unknown tool must fail loud
    with pytest.raises(ConstitutionError):
        load_constitution(root=_write_bad_constitution(tmp_path))


def _write_bad_constitution(tmp_path):
    import shutil
    from pathlib import Path
    real = Path(__file__).parent.parent / "constitution"
    dst = tmp_path / "constitution"
    shutil.copytree(real, dst)
    bad = dst / "agent_types" / "researcher.yaml"
    text = bad.read_text().replace(
        "[query_knowledge_graph, submit_claim, get_job, complete_job]",
        "[does_not_exist]",
    )
    bad.write_text(text)
    return dst
