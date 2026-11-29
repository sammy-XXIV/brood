import csv
import threading
from collections import Counter

import pytest

from bench.run_bench import run
from brood.ledger import Ledger


def inputs(tmp_path):
    tasks = [
        {"id": f"unit-{i}", "kind": kind, "split": "dev", "repo": "unit/fixture",
         "commit": str(i) * 40, "issue_url": f"https://github.com/unit/fixture/issues/{i}",
         "issue": "unit fixture", "targets": ["test_x.py"], "source_paths": ["x.py"],
         "source": str(tmp_path)}
        for i, kind in enumerate(("A", "B", "Mixed"), 1)
    ]
    contestants = [
        {"contestant": name, "model": "unit", "token_cap": 100, "timeout": 60,
         "tools": [], "fake": False}
        for name in ("Parent A", "Parent B", "Child", "Control", "Baseline")
    ]
    return tasks, contestants


class Judge:
    def __init__(self, *args, **kwargs):
        pass

    def grade(self, candidate):
        return {"passed": True, "diff_bytes": 1}


@pytest.mark.parametrize("workers", [2, 3])
def test_fixed_task_groups_overlap_and_preserve_every_attempt_and_error(tmp_path, workers):
    tasks, contestants = inputs(tmp_path)
    barrier = threading.Barrier(workers)
    observed = {}
    restored = {}
    observations_lock = threading.Lock()

    def restore(task_id):
        restored[threading.get_ident()] = task_id
        return True

    def execute(contestant, task, seed):
        thread_id = threading.get_ident()
        assert restored[thread_id] == task["id"]
        with observations_lock:
            attempts = observed.setdefault(thread_id, [])
            first = not attempts
            attempts.append((task["id"], contestant["contestant"], seed))
        if first:
            # A serial runner cannot release this barrier. The main assertion
            # below catches BrokenBarrierError even though run records failures.
            barrier.wait(timeout=5)
        if (task["id"], contestant["contestant"], seed) == ("unit-2", "Child", 1):
            raise RuntimeError("failed execution remains visible")
        return {"fake": False, "tokens": 2, "cost_usd": .001, "seconds": 0,
                "candidate": str(tmp_path)}

    ledger = Ledger(tmp_path / "events")
    destination = tmp_path / "results.csv"
    run(tasks, contestants, execute, ledger, destination, restore=restore,
        frozen={"preregistered": True, "genomes_frozen": True, "preparation_budget_equal": True},
        pilot=True, grader_factory=Judge, workers=workers)

    with destination.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    expected = {(task["id"], name, seed) for task in tasks
                for name in ("Parent A", "Parent B", "Child", "Control", "Baseline")
                for seed in range(3)}
    keys = [(row["task_id"], row["contestant"], int(row["seed"])) for row in rows]
    assert len(keys) == 45
    assert Counter(keys) == Counter(expected)
    assert len(observed) == workers
    expected_groups = ([["unit-1"] * 15 + ["unit-3"] * 15, ["unit-2"] * 15]
                       if workers == 2 else [["unit-1"] * 15, ["unit-2"] * 15, ["unit-3"] * 15])
    assert sorted([attempt[0] for attempt in attempts] for attempts in observed.values()) == expected_groups
    for attempts in observed.values():
        for offset in range(0, len(attempts), 15):
            assert [(name, seed) for _, name, seed in attempts[offset:offset + 15]] == [
                (row["contestant"], seed) for seed in range(3) for row in contestants]
    failures = [row for row in rows if row["error"]]
    assert [(row["task_id"], row["contestant"], row["seed"], row["error"], row["passed"])
            for row in failures] == [("unit-2", "Child", "1", "RuntimeError", "False")]
    assert sum(row["passed"] == "True" for row in rows) == 44
    events = ledger.read()
    assert len(events) == 45
    assert [(event["task_id"], event["contestant"], event["seed"]) for event in events] == keys
    assert sum(event["error"] == "RuntimeError" for event in events) == 1

    saved_results = destination.read_bytes()
    with pytest.raises(ValueError, match="results already contain attempts"):
        run(tasks, contestants, execute, ledger, destination, restore=restore,
            frozen={"preregistered": True, "genomes_frozen": True, "preparation_budget_equal": True},
            pilot=True, grader_factory=Judge, workers=workers)
    assert destination.read_bytes() == saved_results
    assert ledger.read() == events


@pytest.mark.parametrize("workers", [0, 4, -1, True, 1.5, "2"])
def test_worker_count_rejected_before_creating_results(tmp_path, workers):
    tasks, contestants = inputs(tmp_path)
    destination = tmp_path / "results.csv"
    with pytest.raises(ValueError, match="workers"):
        run(tasks, contestants, lambda *_: None, Ledger(tmp_path / "events"), destination,
            restore=lambda _: True,
            frozen={"preregistered": True, "genomes_frozen": True, "preparation_budget_equal": True},
            pilot=True, grader_factory=Judge, workers=workers)
    assert not destination.exists()
