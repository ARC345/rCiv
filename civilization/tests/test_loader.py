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


def test_empty_constitution_file_raises(tmp_path):
    # an empty (or comment-only) constitution.yaml must raise ConstitutionError, not TypeError
    dst = _copy_real_constitution(tmp_path)
    (dst / "constitution.yaml").write_text("")
    with pytest.raises(ConstitutionError):
        load_constitution(root=dst)


def test_missing_agent_types_dir_raises(tmp_path):
    # a missing agent_types/ directory must raise ConstitutionError, not silently return {}
    import shutil

    dst = _copy_real_constitution(tmp_path)
    shutil.rmtree(dst / "agent_types")
    with pytest.raises(ConstitutionError):
        load_constitution(root=dst)


def _copy_real_constitution(tmp_path):
    import shutil
    from pathlib import Path

    real = Path(__file__).parent.parent / "constitution"
    dst = tmp_path / "constitution"
    shutil.copytree(real, dst)
    return dst


def _write_bad_constitution(tmp_path):
    dst = _copy_real_constitution(tmp_path)
    bad = dst / "agent_types" / "researcher.yaml"
    text = bad.read_text().replace(
        "[query_knowledge_graph, submit_claim, get_job, complete_job]",
        "[does_not_exist]",
    )
    bad.write_text(text)
    return dst
