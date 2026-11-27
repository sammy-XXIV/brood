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
    child = mate(a, b, model, tmp_path / "children", ledger, limits, seed=7)
    assert child.meta["parents"] == [a.meta["id"], b.meta["id"]]
    assert child.meta["mutation"] and child.prompt.count(child.meta["mutation"]) == 1
    assert len(model.calls) == 1
    assert set(a.memory.splitlines()) <= set(child.memory.splitlines())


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
