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
