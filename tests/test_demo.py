from pathlib import Path

def test_local_demo_runs_real_tests_and_labels_fake_services(tmp_path):
    from scripts.demo import local_demo
    result = local_demo(tmp_path)
    assert result["simulation"] is True
    assert result["parent"]["tests_passed"] is False
    assert result["delegation"]["tests_passed"] is True
    assert result["delegation"]["fake"] is True
    assert result["rollback_demonstrated"] is True
    assert result["cap_refused"] is True
    assert result["kill_refused"] is True
    assert result["secret_findings"] == []


def test_live_demo_refuses_incomplete_evidence_and_accepts_verified_live_evidence(tmp_path):
    import json
    import pytest
    from brood.genome import load, save
    from brood.ledger import Ledger
    from brood.limits import Limits
    from scripts.demo import live_demo

    with pytest.raises(ValueError, match="missing verified live evidence"):
        live_demo(tmp_path, tmp_path / "out")

    save(load(Path("genomes/parent_a")), tmp_path / "genomes/parent_a")
    save(load(Path("genomes/parent_b")), tmp_path / "genomes/parent_b")
    (tmp_path / "bench").mkdir()
    (tmp_path / "bench/results.csv").write_text("task_id,split,kind,agent,run,passed,tokens,cost_usd,seconds\n")
    ledger = Ledger(tmp_path / ".runtime/live-events.jsonl")
    Limits(tmp_path / ".runtime/live-control", ledger)
    ledger.log("birth_passed", child="brood-child-x", fake=False)
    ev = tmp_path / "evidence"
    ev.mkdir()
    (ev / "failed_birth_live.json").write_text(json.dumps({"canary_restored": True, "child_sprite_deleted": True}))
    (ev / "birth_passed_live.json").write_text(json.dumps({"child": {"id": "brood-child-x"}, "dev_set_size": 16, "fake": False}))
    (ev / "delegation_live.json").write_text(json.dumps({"result": "https://github.com/o/r/pull/1", "tests_passed": True, "fake": False}))

    result = live_demo(tmp_path, tmp_path / "out2")
    assert result["simulation"] is False
    assert result["rollback_demonstrated"] is True
    assert result["secret_findings"] == []
    assert (tmp_path / "out2/data.json").is_file()
