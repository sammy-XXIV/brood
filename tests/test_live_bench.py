import csv
import json
import sqlite3
from pathlib import Path

import pytest

from bench.prepare import original
from brood.genome import save
from brood.ledger import Ledger
from brood.limits import Limits
from brood.live import tree_digest
from brood.mating import fingerprint


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def controller(tmp_path, monkeypatch):
    from scripts import live_bench as module
    monkeypatch.chdir(tmp_path)
    state = tmp_path / ".runtime"
    tools = [{"name": "read_file", "description": "Read files"}]
    parents = [original("parent-a", "Parent A", "Parent A prompt", tools),
               original("parent-b", "Parent B", "Parent B prompt", tools)]
    for suffix, genome in zip(("a", "b"), parents):
        save(genome, tmp_path / "bench/frozen_parents" / ("parent_" + suffix))
    child = original("child", "Child", "Child prompt", tools)
    child.meta.update(parents=["parent-a", "parent-b"], generation=1, birth_score=.5)
    save(child, tmp_path / "genomes/child")
    write(state / "child.json", {"child": child.meta, "genome_folder": "genomes/child",
                                 "parent_genome_sha256": [fingerprint(p) for p in parents]})
    write(tmp_path / "evidence/birth_passed_live.json", {"passed": True})
    Limits(state / "live-control", Ledger(state / "live-events.jsonl")).register("child")
    tasks, proofs = [], []
    for kind, heldout, ids in (("A", 3, [3084]), ("B", 2, [2952]), ("Mixed", 3, [2894])):
        for i in range(8):
            index = len(tasks) + 1
            task_id = f"click-{ids[0]}" if i == 7 else f"task-{index}"
            tasks.append({"id": task_id, "kind": kind, "split": "heldout" if i < heldout else "dev",
                          "repo": "unit/fixture", "commit": f"{index:040x}",
                          "issue_url": f"https://github.com/unit/fixture/issues/{index}",
                          "issue": "Private issue " + task_id, "targets": ["test_x.py"], "source_paths": ["x.py"]})
            source = state / "final_candidates" / task_id / "source"
            source.mkdir(parents=True)
            (source / "x.py").write_bytes(b"x = 1\n")
            proofs.append({"id": task_id, "reference_passed": True,
                           "source_sha256": tree_digest({"x.py": b"x = 1\n"})})
    write(state / "final_candidates/manifest.json", tasks)
    write(state / "final_candidates/heldout_final_eligibility.json", proofs)
    env = {"python": "/venv/python", "python_version": "3.14.4", "pytest": "pytest 8.4.2",
           "wheel_sha256": {".runtime/wheels/pytest.whl": "abc"}}
    names = ("clean_worker3", "clean_worker", "clean_worker4", "judge_base", "judge_base2")
    resources = [{"worker": name.replace("_", "-"), "id": "sprite-" + name,
                  "checkpoint": "v2", **env} for name in names]
    for name, record in zip(names, resources):
        write(state / (name + ".json"), record)
    brokers = [{"name": "broker-a", "id": "sprite-broker-a"},
               {"name": "broker-b", "id": "sprite-broker-b"},
               {"name": "child", "id": "sprite-child"}]
    write(state / "deployment.json", {"sprite": brokers[0]})
    write(state / "partner.json", brokers[1])
    write(state / "child_sprite.json", brokers[2])

    class FakeCLI:
        def __init__(self):
            self.restores = []
            self.prunes = []

        def get(self, name):
            return next(r for r in resources + brokers if r.get("worker", r.get("name")) == name)

        def exec(self, name, args, **kwargs):
            if args[0] == "curl":
                return json.dumps([{"provider": "openrouter", "gateway_base_url": "https://api.sprites.dev/v1/gateway/openrouter/test"}])
            return json.dumps(env)

        def restore(self, worker, checkpoint):
            with sqlite3.connect(state / "live-control/limits.sqlite") as connection:
                assert connection.execute("SELECT 1 FROM resource_leases WHERE resource=?", (worker,)).fetchone()
            self.restores.append((worker, checkpoint))

        def prune_checkpoints(self, worker, keep):
            self.prunes.append((worker, keep))

    cli = FakeCLI()
    attempts = []

    class FakeRunner:
        def __init__(self, cli, root, execution, limits, ledger):
            self.execution = execution

        def prepare_task(self, task):
            # prepare_task acquires its own lease, so its caller cannot hold one.
            with Limits(state / "live-control", Ledger(state / "live-events.jsonl")).resource_lease(self.execution["worker"]):
                pass
            return {"checkpoint": "v3", "source_sha256": task["source_sha256"]}

        def run(self, genome, task, **kwargs):
            attempts.append((self.execution["worker"], genome.meta["id"], task["id"], kwargs))
            return {"fake": False, "tokens": 2, "cost_usd": .001, "seconds": 0, "candidate": task["source"]}

    class FakeJudge:
        def __init__(self, source, targets, **kwargs):
            pass

        def grade(self, candidate):
            return {"passed": True, "diff_bytes": 1}

    class FakeModel:
        is_fake = False

        def __init__(self):
            self.calls = []

        def reserve_cost(self, tokens):
            return tokens * 4 / 1_000_000

        def complete(self, messages, max_tokens):
            self.calls.append(messages)
            return {"content": "Specialist prompt", "tokens": 10, "cost_usd": .00001}

    model = FakeModel()
    monkeypatch.setattr(module, "CLI", lambda *_: cli)
    monkeypatch.setattr(module, "LiveRunner", FakeRunner)
    monkeypatch.setattr(module, "SpriteGrader", FakeJudge)
    monkeypatch.setattr(module, "OpenRouter", lambda *_: model)
    return module, state, cli, model, attempts, proofs


def test_pilot_freezes_family_prepares_once_and_really_restores_each_attempt(controller):
    module, state, cli, model, attempts, _ = controller
    module.main(["--pilot"])
    assert len(attempts) == 45
    assert len(cli.restores) == 45
    assert len(cli.prunes) == 45
    assert len(model.calls) == 1
    prepared = json.loads((state / "benchmark_preparation/completed.json").read_text())
    assert (prepared["tokens"], prepared["cost_usd"], prepared["calls"]) == (10, .00001, 1)
    assert prepared["context"]["preparation_token_cap"] == 72000
    dev_payload = json.loads(model.calls[0][1]["content"])
    assert len(dev_payload) == 16
    assert all(task["id"] not in {"task-1", "task-9", "task-17"} for task in dev_payload)
    expected_worker = {"click-3084": "clean-worker3", "click-2952": "clean-worker", "click-2894": "clean-worker4"}
    for worker, _, task_id, kwargs in attempts:
        assert worker == expected_worker[task_id]
        assert kwargs["purpose"] == "benchmark" and kwargs["transport"] == "exec"
        assert (kwargs["token_cap"], kwargs["timeout"], kwargs["max_steps"]) == (32000, 180, 20)
    with Path("bench/pilot_results.csv").open() as stream:
        assert len(list(csv.DictReader(stream))) == 45
    with pytest.raises(ValueError, match="started|attempts"):
        module.main(["--pilot"])
    assert len(model.calls) == 1 and len(attempts) == 45


@pytest.mark.parametrize("failure", ["birth", "eligibility", "hash", "parent", "environment"])
def test_gates_refuse_before_control_or_scoring(controller, failure):
    module, state, _, model, attempts, proofs = controller
    if failure == "birth":
        Path("evidence/birth_passed_live.json").unlink()
    elif failure == "eligibility":
        proofs.pop()
        write(state / "final_candidates/heldout_final_eligibility.json", proofs)
    elif failure == "hash":
        (state / "final_candidates/task-1/source/x.py").write_text("x = 2\n")
    elif failure == "parent":
        Path("bench/frozen_parents/parent_a/prompt.md").write_text("Changed parent")
    else:
        path = state / "judge_base2.json"
        record = json.loads(path.read_text())
        record["wheel_sha256"] = {"different": "hash"}
        write(path, record)
    with pytest.raises((ValueError, FileNotFoundError)):
        module.main(["--pilot"])
    assert model.calls == [] and attempts == []


def test_uncertain_control_call_is_never_repeated(controller):
    module, _, _, model, attempts, _ = controller
    def fail(*args):
        model.calls.append("uncertain")
        raise TimeoutError("unknown delivery")
    model.complete = fail
    with pytest.raises(TimeoutError):
        module.main(["--pilot"])
    with pytest.raises(ValueError, match="uncertain|preparation"):
        module.main(["--pilot"])
    assert model.calls == ["uncertain"] and attempts == []


def test_full_requires_clean_pilot_and_reuses_frozen_preparation(controller):
    module, _, _, model, attempts, _ = controller
    with pytest.raises((ValueError, FileNotFoundError)):
        module.main(["--full"])
    assert model.calls == []
    module.main(["--pilot"])
    module.main(["--full"])
    assert len(model.calls) == 1
    assert len(attempts) == 405
    with Path("bench/results.csv").open() as stream:
        assert len(list(csv.DictReader(stream))) == 360


def test_full_refuses_pilot_accounting_failure(controller):
    module, _, _, model, attempts, _ = controller
    module.main(["--pilot"])
    path = Path("bench/pilot_results.csv")
    with path.open() as stream:
        reader = csv.DictReader(stream)
        rows, fields = list(reader), reader.fieldnames
    rows[0]["error"] = "ValueError"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match="pilot"):
        module.main(["--full"])
    assert len(model.calls) == 1 and len(attempts) == 45


def test_scoring_failure_remains_recorded_without_a_claim(controller, monkeypatch):
    module, state, _, _, attempts, _ = controller

    class BrokenJudge:
        def __init__(self, *args, **kwargs):
            raise ValueError("independent judge unavailable")

    monkeypatch.setattr(module, "SpriteGrader", BrokenJudge)
    result = module.main(["--pilot"])
    assert result["complete"] is False and result["established"] is False
    assert len(attempts) == 45
    with Path("bench/pilot_results.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 45 and all(row["error"] == "ValueError" for row in rows)
    assert all(row["tokens"] == "2" and row["passed"] == "False" for row in rows)
    assert json.loads((state / "benchmark_runs/pilot_summary.json").read_text())["complete"] is False


def test_full_refuses_modified_frozen_genome(controller):
    module, _, _, model, attempts, _ = controller
    module.main(["--pilot"])
    Path("bench/frozen_benchmark/child/prompt.md").write_text("Changed child")
    with pytest.raises(ValueError, match="snapshot changed"):
        module.main(["--full"])
    assert len(model.calls) == 1 and len(attempts) == 45
