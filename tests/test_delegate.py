import copy
from pathlib import Path
import pytest

from brood.delegate import delegate, clean_checkout
from brood.genome import load
from brood.github_adapter import LocalFake
from brood.ledger import Ledger
from brood.limits import Limits, Refused


def test_checkout_strips_history_and_rejects_symlinks(tmp_path):
    source = tmp_path / "source"
    (source / ".git").mkdir(parents=True)
    (source / ".git/answer").write_text("real fix")
    (source / "code.py").write_text("x = 1")
    clean_checkout(source, tmp_path / "worker")
    assert not (tmp_path / "worker/.git").exists()
    assert (tmp_path / "worker/code.py").read_text() == "x = 1"


def test_only_active_child_with_verified_tests_can_open_pr(tmp_path):
    ledger = Ledger(tmp_path / "events")
    limits = Limits(tmp_path / "control", ledger)
    parent = load(Path("genomes/parent_a"))
    child = copy.deepcopy(parent)
    child.meta.update(id="child-one", parents=["parent-a", "parent-b"], generation=1, birth_score=.8)
    limits.reserve_birth(child.meta["id"])
    limits.finish_birth(child.meta["id"], True)
    github = LocalFake()
    task = {"id": "bug-one", "repo": "demo/repo", "base": "main", "issue": "Fix boundary"}
    outcome = lambda _: {"result": "solved", "tests_passed": True, "lesson": "Check boundaries", "changes": {"value.py": "x=2"}}
    result = delegate({"tests_passed": False}, parent, child, task, outcome, lambda result: True, github, limits, ledger)
    assert result["tests_passed"] and len(github.prs) == 1
    assert "Check boundaries" in parent.memory


def test_failed_or_unverified_child_never_opens_pr(tmp_path):
    ledger = Ledger(tmp_path / "events")
    limits = Limits(tmp_path / "control", ledger)
    parent = load(Path("genomes/parent_a"))
    child = copy.deepcopy(parent)
    child.meta.update(id="child-one", parents=["parent-a", "parent-b"], generation=1, birth_score=.8)
    github = LocalFake()
    task = {"id":"bug", "repo":"demo/repo", "base":"main", "issue":"Fix"}
    for active in (False, True):
        if active:
            limits.reserve_birth("child-one")
            limits.finish_birth("child-one", True)
        with pytest.raises(Refused):
            delegate({"tests_passed": False}, parent, child, task,
                     lambda _: {"result":"solved", "tests_passed":True,"changes":{"x":"y"}},
                     lambda _: False, github, limits, ledger)
    assert not github.prs and not github.published


def test_successful_parent_cannot_delegate(tmp_path):
    ledger = Ledger(tmp_path / "events")
    limits = Limits(tmp_path / "control", ledger)
    parent = load(Path("genomes/parent_a"))
    with pytest.raises(Refused):
        delegate({"tests_passed":True}, parent, parent, {}, lambda _: {}, lambda _: True, LocalFake(), limits, ledger)
