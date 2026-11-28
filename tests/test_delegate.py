import copy
from pathlib import Path
import pytest

from brood.delegate import delegate, clean_checkout, VerifiedPatch
from brood.genome import load
from brood.github_adapter import LocalFake
from brood.ledger import Ledger
from brood.limits import Limits, Refused

def failed_attempt(ledger,task_id="bug-one"):
    value={"agent":"parent-a","run_id":"parent-run","task_id":task_id,"tests_passed":False,"tests_ran":True,"test_exit_code":1}
    ledger.log("task_result",**value)
    return value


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
    task = {"id": "bug-one", "repo": "demo/repo", "base": "main", "base_sha":"a"*40, "issue": "Fix boundary"}
    outcome = lambda _: {"result": "solved", "tests_passed": True, "lesson": "Check boundaries", "changes": {"value.py": "x=2"}}
    result = delegate(failed_attempt(ledger), parent, child, task, outcome,
                      lambda result: VerifiedPatch("a"*40,{"value.py":"x=2"}), github, limits, ledger)
    assert result["tests_passed"] and len(github.prs) == 1
    assert "Check boundaries" in parent.memory


def test_refused_parent_is_not_a_test_failure(tmp_path):
    ledger=Ledger(tmp_path/"events")
    limits=Limits(tmp_path/"control",ledger)
    parent=load(Path("genomes/parent_a"))
    with pytest.raises(Refused):
        delegate({"tests_passed":False},parent,parent,{},lambda _: {},lambda _:True,LocalFake(),limits,ledger)


def test_published_changes_come_from_verified_artifact(tmp_path):
    ledger=Ledger(tmp_path/"events"); limits=Limits(tmp_path/"control",ledger)
    parent=load(Path("genomes/parent_a")); child=copy.deepcopy(parent)
    child.meta.update(id="child-one",parents=["parent-a","parent-b"],generation=1,birth_score=1)
    limits.reserve_birth("child-one"); limits.finish_birth("child-one",True)
    github=LocalFake()
    task={"id":"bug-one","repo":"demo/repo","base":"main","base_sha":"a"*40,"issue":"Fix"}
    delegate(failed_attempt(ledger),parent,child,task,
             lambda _: {"result":"solved","tests_passed":True,"changes":{"evil.py":"ungraded"}},
             lambda _:VerifiedPatch("a"*40,{"value.py":"verified"}),github,limits,ledger)
    assert github.published[0]["changes"] == {"value.py":"verified"}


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
