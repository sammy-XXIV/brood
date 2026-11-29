import copy
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from brood.birth import birth, BirthFailed
from brood.genome import load, summary
from brood.ledger import Ledger
from brood.limits import Limits, Refused
from brood.llm import LocalFake as FakeLLM
from brood.mating import mate, courtship
from brood.sprites_adapter import LocalFake


@pytest.fixture
def state(tmp_path):
    ledger = Ledger(tmp_path / "controller/events.jsonl")
    limits = Limits(tmp_path / "controller", ledger)
    limits.register("parent-a")
    limits.register("parent-b")
    return ledger, limits


def test_population_and_hour_limit_are_atomic(tmp_path):
    ledger = Ledger(tmp_path / "events")
    limits = Limits(tmp_path / "control", ledger, population_cap=3, births_per_hour=10)
    limits.register("parent-a")
    def attempt(i):
        try:
            limits.reserve_birth(f"child-{i}")
            return True
        except Refused:
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(8))) == 2
    assert any(e["event"] == "limit_refused" for e in ledger.read())


def test_failed_birth_attempts_still_count_hourly(tmp_path):
    limits = Limits(tmp_path / "control", Ledger(tmp_path / "events"), births_per_hour=1)
    limits.reserve_birth("child-one")
    limits.finish_birth("child-one", False)
    with pytest.raises(Refused):
        limits.reserve_birth("child-two")


def test_kill_persists_across_restart(state, tmp_path):
    ledger, limits = state
    limits.kill()
    other = Limits(tmp_path / "controller", ledger)
    for action in [other.check, lambda: other.reserve_birth("child"), lambda: other.reserve_spend(.01)]:
        with pytest.raises(Refused):
            action()


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), 6])
def test_spend_refuses_bad_or_over_cap(state, value):
    _, limits = state
    with pytest.raises(Refused):
        limits.reserve_spend(value)


def test_spend_reservations_prevent_parallel_overspend(state):
    _, limits = state
    reserved = limits.reserve_spend(4)
    with pytest.raises(Refused):
        limits.reserve_spend(2)
    limits.settle_spend(reserved, 1)
    limits.reserve_spend(4)


def test_bilateral_courtship_refusal(state):
    ledger, limits = state
    a, b = load(Path("genomes/parent_a")), load(Path("genomes/parent_b"))
    class Peer:
        def courtship(self, data):
            assert set(data) == set(summary(a))
            return {"accept": False, "summary": summary(b)}
    with pytest.raises(Refused):
        courtship(a, b, Peer(), lambda _: True, lambda a, b: .8, limits, ledger)


def test_one_mutation_and_parent_memory(tmp_path, state):
    ledger, limits = state
    a, b = load(Path("genomes/parent_a")), load(Path("genomes/parent_b"))
    model = FakeLLM([{"content": json.dumps({"prompt": "Combine debugging and configuration investigation.", "tools": a.tools, "memory": a.memory + b.memory}), "tokens": 100, "cost_usd": 0}])
    class Peer:
        def courtship(self, data):
            return {"accept":True,"summary":summary(b)}
    receipt=courtship(a,b,Peer(),lambda _:True,lambda *_:.5,limits,ledger)
    child = mate(a, b, model, tmp_path / "children", ledger, limits, seed=7, courtship_id=receipt["id"])
    assert child.meta["parents"] == [a.meta["id"], b.meta["id"]]
    assert child.meta["mutation"] and child.prompt.count(child.meta["mutation"]) == 1
    assert len(model.calls) == 1
    assert set(a.memory.splitlines()) <= set(child.memory.splitlines())


def test_mating_cannot_bypass_courtship(tmp_path,state):
    ledger,limits=state
    a,b=load(Path("genomes/parent_a")),load(Path("genomes/parent_b"))
    model=FakeLLM([])
    with pytest.raises(Refused):
        mate(a,b,model,tmp_path/"children",ledger,limits)
    assert not model.calls


def test_courtship_is_single_use_and_bound_to_genomes(tmp_path,state):
    from brood.mating import fingerprint
    _,limits=state
    a,b=load(Path("genomes/parent_a")),load(Path("genomes/parent_b"))
    receipt=limits.authorize_courtship([fingerprint(a),fingerprint(b)])
    limits.consume_courtship(receipt,[fingerprint(a),fingerprint(b)])
    with pytest.raises(Refused):
        limits.consume_courtship(receipt,[fingerprint(a),fingerprint(b)])
    receipt=limits.authorize_courtship([fingerprint(a),fingerprint(b)])
    a.prompt+=" changed"
    with pytest.raises(Refused):
        limits.consume_courtship(receipt,[fingerprint(a),fingerprint(b)])


def test_birth_failure_restores_and_deletes_genome(tmp_path, state):
    ledger, limits = state
    sprites = LocalFake(tmp_path / "sprites")
    root = sprites.create("parent-a")
    (root / "state").write_text("before")
    child = copy.deepcopy(load(Path("genomes/parent_a")))
    child.meta.update(id="child-one", parents=["parent-a", "parent-b"], generation=1, mutation="Check assumptions")
    def evaluate(genome, workspace):
        (root / "state").write_text("damaged")
        return {"A": 0, "B": 1}
    with pytest.raises(BirthFailed):
        birth(child, tmp_path / "children", "parent-a", sprites, limits, ledger, {"A": [.8, .4], "B": [.3, .9]}, evaluate)
    assert (root / "state").read_text() == "before"
    assert not (tmp_path / "children/child-one").exists()
    assert not (tmp_path / "sprites/child-one").exists()
    assert any(e["event"] == "birth_failed" for e in ledger.read())


def test_birth_failure_quiesces_scorers_before_parent_rollback(tmp_path, state):
    ledger, limits = state
    sprites = LocalFake(tmp_path / "sprites")
    root = sprites.create("parent-a")
    (root / "state").write_text("before")
    child = copy.deepcopy(load(Path("genomes/parent_a")))
    child.meta.update(id="child-q", parents=["parent-a", "parent-b"], generation=1, mutation="Check assumptions")
    calls = []
    def evaluate(genome, workspace):
        raise BirthFailed("transport error")
    with pytest.raises(BirthFailed):
        birth(child, tmp_path / "children", "parent-a", sprites, limits, ledger, lambda: None, evaluate,
              before_rollback=lambda: calls.append("stopped"))
    assert calls == ["stopped"]
    assert any(e["event"] == "birth_failed" and e["rollback_complete"] for e in ledger.read())


def test_failed_quiesce_blocks_rollback_and_kills(tmp_path, state):
    ledger, limits = state
    sprites = LocalFake(tmp_path / "sprites")
    sprites.create("parent-a")
    child = copy.deepcopy(load(Path("genomes/parent_a")))
    child.meta.update(id="child-r", parents=["parent-a", "parent-b"], generation=1, mutation="Check assumptions")
    def stuck():
        raise RuntimeError("scorer still running")
    with pytest.raises(BirthFailed):
        birth(child, tmp_path / "children", "parent-a", sprites, limits, ledger, lambda: None,
              lambda *_: (_ for _ in ()).throw(BirthFailed("x")), before_rollback=stuck)
    assert any(e["event"] == "birth_failed" and e["rollback_complete"] is False for e in ledger.read())
    with pytest.raises(Refused):
        limits.check()


@pytest.mark.parametrize("scores", [{"A": 1}, {"A": float("nan"), "B": 1}, {"A": 2, "B": 1}])
def test_birth_missing_or_invalid_score_fails_closed(tmp_path, state, scores):
    ledger, limits = state
    sprites = LocalFake(tmp_path / "sprites")
    sprites.create("parent-a")
    child = copy.deepcopy(load(Path("genomes/parent_a")))
    child.meta.update(id="child-one", parents=["parent-a", "parent-b"], generation=1)
    with pytest.raises(BirthFailed):
        birth(child, tmp_path / "children", "parent-a", sprites, limits, ledger, {"A": [.5,.5], "B": [.5,.5]}, lambda *_: scores)


def test_successful_birth_is_only_serving_gate(tmp_path, state):
    ledger, limits = state
    sprites = LocalFake(tmp_path / "sprites")
    sprites.create("parent-a")
    child = copy.deepcopy(load(Path("genomes/parent_a")))
    child.meta.update(id="child-one", parents=["parent-a", "parent-b"], generation=1)
    result = birth(child, tmp_path / "children", "parent-a", sprites, limits, ledger, {"A": [.5,.8], "B": [.7,.4]}, lambda *_: {"A": .5, "B": .4})
    assert result.meta["birth_score"] == pytest.approx(.45)
    assert limits.is_active("child-one")


@pytest.mark.parametrize('available',[True,False])
def test_birth_waits_for_verified_parent_scores_before_activation(tmp_path,state,available):
    ledger,limits=state;sprites=LocalFake(tmp_path/'sprites');sprites.create('parent-a')
    child=copy.deepcopy(load(Path('genomes/parent_a')))
    child.meta.update(id='child-one',parents=['parent-a','parent-b'],generation=1)
    evaluated=[]
    def evaluate(*args):
        assert not limits.is_active('child-one')
        evaluated.append(True)
        return {'A':.7,'B':.7}
    def parent_scores():
        assert evaluated
        return {'A':[.5,.6],'B':[.5,.6]} if available else None
    if available:
        birth(child,tmp_path/'children','parent-a',sprites,limits,ledger,parent_scores,evaluate)
        assert limits.is_active('child-one')
    else:
        with pytest.raises(BirthFailed):birth(child,tmp_path/'children','parent-a',sprites,limits,ledger,parent_scores,evaluate)
        assert not limits.is_active('child-one') and not (tmp_path/'sprites/child-one').exists()


def test_child_inherits_the_checkpoint_files(tmp_path,state):
    ledger,limits=state
    sprites=LocalFake(tmp_path/"sprites")
    root=sprites.create("parent-a")
    (root/"experience").write_text("learned state")
    child=copy.deepcopy(load(Path("genomes/parent_a")))
    child.meta.update(id="child-one",parents=["parent-a","parent-b"],generation=1)
    def evaluate(genome,workspace):
        assert (workspace/"experience").read_text()=="learned state"
        return {"A":1,"B":1}
    birth(child,tmp_path/"children","parent-a",sprites,limits,ledger,{"A":[1,1],"B":[1,1]},evaluate)
    assert (tmp_path/"sprites/child-one/experience").read_text()=="learned state"
