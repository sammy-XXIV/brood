import copy
from pathlib import Path
import pytest

from brood.genome import load, save
from brood.github_adapter import LocalFake
from brood.ledger import Ledger
from brood.limits import Limits, Refused
from scripts.live_delegate import diff_changes, run_live_delegation


def _setup_family(tmp_path):
    ledger = Ledger(tmp_path / "events.jsonl")
    limits = Limits(tmp_path / "control", ledger)
    parent_a = load(Path("genomes/parent_a"))
    parent_b = load(Path("genomes/parent_b"))
    save(parent_a, tmp_path / "genomes/parent_a")
    save(parent_b, tmp_path / "genomes/parent_b")
    save(parent_a, tmp_path / "frozen/parent_a")
    save(parent_b, tmp_path / "frozen/parent_b")
    child = copy.deepcopy(parent_a)
    child.meta.update(id="brood-child-test123", parents=["parent-a", "parent-b"], generation=1, birth_score=0.75)
    save(child, tmp_path / "genomes/children/brood-child-test123")
    limits.reserve_birth(child.meta["id"])
    limits.finish_birth(child.meta["id"], True)
    parent_attempt = {
        "agent": "parent-a",
        "run_id": "run-1",
        "task_id": "click-3084",
        "tests_passed": False,
        "tests_ran": True,
        "test_exit_code": 1,
    }
    ledger.log("task_result", **parent_attempt)
    return ledger, limits, parent_attempt


def test_diff_changes_skips_github_workflows_and_tracks_edits(tmp_path):
    src = tmp_path / "src"
    cand = tmp_path / "cand"
    (src / ".github").mkdir(parents=True)
    (cand / ".github").mkdir(parents=True)
    (src / ".github/ci.yml").write_text("old")
    (cand / ".github/ci.yml").write_text("new")
    (src / "app.py").write_text("x = 1\n", newline="\n")
    (cand / "app.py").write_text("x = 2\n", newline="\n")
    assert diff_changes(src, cand) == {"app.py": "x = 2\n"}


def test_live_delegation_requires_frozen_parents_and_publishes_verified_patch(tmp_path):
    ledger, limits, parent_attempt = _setup_family(tmp_path)
    src = tmp_path / "source"
    cand = tmp_path / "candidate"
    src.mkdir()
    cand.mkdir()
    (src / "fix.py").write_text("a = 1\n", newline="\n")
    (cand / "fix.py").write_text("a = 2\n", newline="\n")
    issue_meta = {
        "repo": "sammy-XXIV/brood-click",
        "task_id": "click-3084",
        "branch": "brood/reproduce-3084",
        "base_sha": "8f54f6e80e492f737fa3bcd573947b2e54e14ccd",
    }
    github = LocalFake()
    outcome = run_live_delegation(
        parent_folder=tmp_path / "genomes/parent_a",
        child_folder=tmp_path / "genomes/children/brood-child-test123",
        frozen_parents=tmp_path / "frozen",
        parent_attempt=parent_attempt,
        issue_meta=issue_meta,
        task_source=src,
        task_targets=["tests/test_fix.py"],
        issue_text="Fix bug",
        execute_child=lambda c, t: {"result": "solved", "tests_passed": True, "candidate": str(cand), "lesson": "Validate input"},
        grade_candidate=lambda p: {"passed": True, "reason": "pass"},
        github=github,
        limits=limits,
        ledger=ledger,
    )
    assert outcome["tests_passed"] is True
    assert len(github.prs) == 1
    assert github.published[0]["changes"] == {"fix.py": "a = 2\n"}
    assert "Validate input" in load(tmp_path / "genomes/parent_a").memory
    assert "Validate input" not in load(tmp_path / "frozen/parent_a").memory


def test_live_delegation_refuses_when_grader_fails_or_frozen_missing(tmp_path):
    ledger, limits, parent_attempt = _setup_family(tmp_path)
    src = tmp_path / "source"
    cand = tmp_path / "candidate"
    src.mkdir()
    cand.mkdir()
    (src / "fix.py").write_text("a = 1\n", newline="\n")
    (cand / "fix.py").write_text("a = 2\n", newline="\n")
    issue_meta = {
        "repo": "sammy-XXIV/brood-click",
        "task_id": "click-3084",
        "branch": "brood/reproduce-3084",
        "base_sha": "8f54f6e80e492f737fa3bcd573947b2e54e14ccd",
    }
    github = LocalFake()
    with pytest.raises(Refused):
        run_live_delegation(
            parent_folder=tmp_path / "genomes/parent_a",
            child_folder=tmp_path / "genomes/children/brood-child-test123",
            frozen_parents=tmp_path / "missing_frozen",
            parent_attempt=parent_attempt,
            issue_meta=issue_meta,
            task_source=src,
            task_targets=["tests/test_fix.py"],
            issue_text="Fix bug",
            execute_child=lambda c, t: {"result": "solved", "tests_passed": True, "candidate": str(cand)},
            grade_candidate=lambda p: {"passed": True},
            github=github,
            limits=limits,
            ledger=ledger,
        )
    with pytest.raises(Refused):
        run_live_delegation(
            parent_folder=tmp_path / "genomes/parent_a",
            child_folder=tmp_path / "genomes/children/brood-child-test123",
            frozen_parents=tmp_path / "frozen",
            parent_attempt=parent_attempt,
            issue_meta=issue_meta,
            task_source=src,
            task_targets=["tests/test_fix.py"],
            issue_text="Fix bug",
            execute_child=lambda c, t: {"result": "solved", "tests_passed": True, "candidate": str(cand)},
            grade_candidate=lambda p: {"passed": False, "reason": "red tests"},
            github=github,
            limits=limits,
            ledger=ledger,
        )
    assert not github.prs
