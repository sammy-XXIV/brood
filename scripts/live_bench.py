"""Operator-only, one-shot live benchmark. Run as python -m scripts.live_bench."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
from dataclasses import asdict
from pathlib import Path
from queue import Queue

from bench import prepare
from bench.grade import snapshot
from bench.make_tasks import validate_manifest
from bench.run_bench import CONTESTANTS, aggregate, evaluate_win, run
from bench.sprite_grade import SpriteGrader
from brood.genome import load, save
from brood.ledger import Ledger
from brood.limits import Limits
from brood.live import LiveRunner, tree_digest
from brood.llm import OpenRouter
from brood.mating import fingerprint
from brood.sprites_adapter import CLI, SpriteGateway, connector_url

MODEL = "openai/gpt-4.1-mini"
TOKEN_CAP, TIMEOUT, MAX_STEPS, PREPARATION_CAP = 32000, 180, 20, 72000
PILOT_IDS = ("click-3084", "click-2952", "click-2894")
GENOME_FOLDERS = {"Parent A": "parent_a", "Parent B": "parent_b", "Child": "child",
                  "Control": "control", "Baseline": "baseline"}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def write_new(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())


def eligible_tasks(manifest, eligibility):
    tasks = validate_manifest(read(manifest))
    proofs = read(eligibility)
    if isinstance(proofs, dict):
        proofs = proofs["tasks"]
    by_id = {proof["id"]: proof for proof in proofs}
    if len(by_id) != len(proofs) or set(by_id) != {task["id"] for task in tasks}:
        raise ValueError("all 24 tasks require unique independent gold eligibility")
    result = []
    keys = ("id", "kind", "split", "repo", "commit", "issue_url", "issue", "targets", "source_paths")
    for task in tasks:
        # Only the constructed source checkout crosses the execution boundary.
        source = Path(manifest).parent / task["id"] / "source"
        if not source.is_dir() or source.is_symlink() or source.parent.is_symlink():
            raise ValueError("constructed source checkout required")
        source_hash = tree_digest(snapshot(source))
        proof = by_id[task["id"]]
        if proof.get("reference_passed") is not True or proof.get("source_sha256") != source_hash:
            raise ValueError("task gold eligibility missing or source changed: " + task["id"])
        result.append({**{key: task[key] for key in keys}, "source": str(source.resolve()),
                       "source_sha256": source_hash})
    return result


def family(root, state, limits):
    evidence = read(root / "evidence/birth_passed_live.json")
    if evidence.get("fake", False) is not False:
        raise ValueError("fake birth evidence refused")
    record = read(state / "child.json")
    child = load(root / record["genome_folder"])
    if (child.meta["id"] != record["child"]["id"] or child.meta["birth_score"] is None
            or not limits.is_active(child.meta["id"])):
        raise ValueError("birth-approved active child required")
    parents = [load(root / "bench/frozen_parents" / ("parent_" + suffix)) for suffix in ("a", "b")]
    if [fingerprint(genome) for genome in parents] != record["parent_genome_sha256"]:
        raise ValueError("frozen parents differ from child crossover")
    if child.meta["parents"] != [genome.meta["id"] for genome in parents]:
        raise ValueError("child parent identities differ")
    if child.tools != parents[0].tools or parents[1].tools != parents[0].tools:
        raise ValueError("equal tools required")
    return {"Parent A": parents[0], "Parent B": parents[1], "Child": child}


def resources(cli, state):
    workers = [read(state / name) for name in ("clean_worker3.json", "clean_worker.json", "clean_worker4.json")]
    judges = [read(state / name) for name in ("judge_base.json", "judge_base2.json")]
    brokers = [read(state / "deployment.json")["sprite"], read(state / "partner.json"), read(state / "child_sprite.json")]
    fields = ("python", "python_version", "pytest", "wheel_sha256")
    environment = {key: workers[0][key] for key in fields}
    if not environment["wheel_sha256"]:
        raise ValueError("pinned test environment required")
    if len({row["worker"] for row in workers + judges}) != 5:
        raise ValueError("five independent execution and judging resources required")
    for row in workers + judges:
        if any(row[key] != environment[key] for key in fields):
            raise ValueError("unequal worker test environment")
        if not row["checkpoint"] or cli.get(row["worker"])["id"] != row["id"]:
            raise ValueError("resource identity or checkpoint mismatch")
        probe = (
            "import os,sys,json,hashlib,pathlib,pytest; os.chdir('/home/sprite/brood'); "
            "print(json.dumps({'python':sys.executable,'python_version':sys.version.split()[0],"
            "'pytest':'pytest '+pytest.__version__,'wheel_sha256':"
            "{p:hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest() for p in "
            + repr(list(environment["wheel_sha256"])) + "}}))"
        )
        actual = json.loads(cli.exec(row["worker"], [row["python"], "-c", probe]))
        if actual != environment:
            raise ValueError("live worker test environment differs from frozen record")
    for broker in brokers:
        if cli.get(broker["name"])["id"] != broker["id"]:
            raise ValueError("broker identity mismatch")
    gateways = []
    for broker in brokers:
        discovery = json.loads(cli.exec(broker["name"], ["curl", "--fail", "--silent", "--max-time", "20",
                                                               "https://api.sprites.dev/v1/gateway/list"]))
        gateways.append(connector_url(discovery, "openrouter"))
    return workers, judges, brokers, gateways, environment


def prepare_once(state, tasks, tools, model, limits, ledger):
    folder = state / "benchmark_preparation"
    context = {"dev_sha256": digest(tasks), "tools_sha256": digest(tools), "model": MODEL,
               "rate": 4, "preparation_token_cap": PREPARATION_CAP}
    started, completed = folder / "started.json", folder / "completed.json"
    if completed.exists():
        record = read(completed)
        genome = load(folder / "control")
        if record["context"] != context or record["genome_sha256"] != fingerprint(genome):
            raise ValueError("frozen Control preparation changed")
        return genome, record
    if started.exists():
        raise ValueError("uncertain Control preparation; never repeat its model call")
    if model.is_fake:
        raise ValueError("live Control preparation requires a real provider")
    write_new(started, context)

    class MeteredModel:
        is_fake = False

        def reserve_cost(self, tokens):
            return model.reserve_cost(tokens)

        def complete(self, messages, max_tokens):
            self.reply = model.complete(messages, max_tokens)
            return self.reply

    metered = MeteredModel()
    genome = prepare.control(metered, tasks, tools, PREPARATION_CAP, limits, ledger)
    save(genome, folder / "control")
    record = {"context": context, "genome_sha256": fingerprint(genome),
              "tokens": metered.reply["tokens"], "cost_usd": metered.reply["cost_usd"], "calls": 1}
    write_new(completed, record)
    return genome, record


def frozen_family(root, genomes, tasks, preparation, environment):
    folder = root / "bench/frozen_benchmark"
    code_root = Path(__file__).resolve().parents[1]
    code = {str(path.relative_to(code_root)).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in [*sorted((code_root / "brood").glob("*.py")),
                         *sorted((code_root / "bench").glob("*.py")), Path(__file__).resolve()]}
    schedule = {"model": MODEL, "rate": 4, "token_cap": TOKEN_CAP, "timeout": TIMEOUT,
                "max_steps": MAX_STEPS, "seeds": [0, 1, 2], "preparation": preparation,
                "test_environment": environment, "code_sha256": code,
                "preregistered_sha256": hashlib.sha256((code_root / "bench/WIN_CONDITION.md").read_bytes()).hexdigest()}
    expected = {"model": MODEL, "token_cap": TOKEN_CAP, "timeout": TIMEOUT,
                "manifest_sha256": digest(tasks), "genome_hashes": {name: digest(asdict(g)) for name, g in genomes.items()}}
    if not (folder / "freeze.json").exists():
        write_new(folder / "started.json", {"manifest_sha256": digest(tasks)})
        write_new(folder / "manifest.json", tasks)
        write_new(folder / "schedule.json", schedule)
        for name, genome in genomes.items():
            save(genome, folder / GENOME_FOLDERS[name])
        prepare.freeze(genomes, tasks, MODEL, TOKEN_CAP, TIMEOUT, folder / "freeze.json")
    record = read(folder / "freeze.json")
    if any(record[key] != value for key, value in expected.items()) or read(folder / "schedule.json") != schedule:
        raise ValueError("benchmark freeze changed")
    saved = {name: load(folder / GENOME_FOLDERS[name]) for name in genomes}
    if read(folder / "manifest.json") != tasks or any(digest(asdict(saved[n])) != expected["genome_hashes"][n] for n in saved):
        raise ValueError("benchmark snapshot changed")
    return saved, digest({"freeze": record, "schedule": schedule}), folder


def clean_results(path, tasks):
    with Path(path).open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    expected = {(task["id"], name, seed) for task in tasks for name in CONTESTANTS for seed in range(3)}
    try:
        keys = [(r["task_id"], r["contestant"], int(r["seed"])) for r in rows]
        valid = len(keys) == len(expected) and set(keys) == expected
        provenance = {task["id"]: (task["kind"], task["split"]) for task in tasks}
        for row in rows:
            valid &= (row["fake"] == "False" and row["error"] in ("", "task_timeout")
                      and row["passed"] in ("True", "False") and 0 < int(row["tokens"]) <= TOKEN_CAP
                      and 0 <= float(row["cost_usd"]) < math.inf and 0 <= float(row["seconds"]) < math.inf
                      and int(row["diff_bytes"]) >= 0
                      and (row["kind"], row["split"]) == provenance[row["task_id"]])
    except (KeyError, ValueError, TypeError):
        valid = False
    if not valid:
        raise ValueError("incomplete pilot/full results or infrastructure/accounting errors")
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", default="sprite")
    parser.add_argument("--org")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pilot", action="store_true")
    mode.add_argument("--full", action="store_true")
    parser.add_argument("--state", type=Path, default=Path(".runtime"))
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--eligibility", type=Path)
    args = parser.parse_args(argv)
    root, state = Path.cwd(), args.state.resolve()
    ledger = Ledger(state / "live-events.jsonl")
    limits = Limits(state / "live-control", ledger)
    limits.check()
    genomes = family(root, state, limits)
    tasks = eligible_tasks(args.manifest or state / "final_candidates/manifest.json",
                           args.eligibility or state / "final_candidates/heldout_final_eligibility.json")
    pilot = [next(task for task in tasks if task["id"] == identifier) for identifier in PILOT_IDS]
    if [(task["kind"], task["split"]) for task in pilot] != [("A", "dev"), ("B", "dev"), ("Mixed", "dev")]:
        raise ValueError("pilot must be the three preregistered dev tasks")
    selected = pilot if args.pilot else tasks
    mode_name = "pilot" if args.pilot else "full"
    marker = state / "benchmark_runs" / (mode_name + "_started.json")
    destination = root / "bench" / ("pilot_results.csv" if args.pilot else "results.csv")
    if marker.exists():
        raise ValueError("benchmark already started; preserve uncertain attempts without retries")
    if destination.exists():
        with destination.open(newline="", encoding="utf-8") as stream:
            if list(csv.DictReader(stream)):
                raise ValueError("results already contain attempts")
    if args.full:
        clean_results(root / "bench/pilot_results.csv", pilot)
    cli = CLI(args.cli, args.org)
    workers, judges, brokers, gateways, environment = resources(cli, state)
    model = OpenRouter(SpriteGateway(cli, brokers[0]["name"], gateways[0]), MODEL, 4)
    dev = [task for task in tasks if task["split"] == "dev"]
    if brokers[2]["name"] != genomes["Child"].meta["id"]:
        raise ValueError("child broker identity differs from approved child")
    with limits.resource_lease(brokers[0]["name"]):
        genomes["Control"], preparation = prepare_once(state, dev, genomes["Parent A"].tools, model, limits, ledger)
    genomes["Baseline"] = prepare.baseline(genomes["Parent A"].tools)
    # Baseline timestamps are metadata, so reuse the original frozen baseline.
    baseline_folder = root / "bench/frozen_benchmark/baseline"
    if baseline_folder.exists():
        previous = load(baseline_folder)
        if (previous.prompt, previous.memory, previous.tools) != (genomes["Baseline"].prompt, "", genomes["Baseline"].tools):
            raise ValueError("frozen Baseline changed")
        genomes["Baseline"] = previous
    genomes, freeze_hash, folder = frozen_family(root, genomes, tasks, preparation, environment)
    if args.full and read(state / "benchmark_runs/pilot_started.json")["freeze_sha256"] != freeze_hash:
        raise ValueError("pilot used a different benchmark freeze")

    runners = [LiveRunner(cli, root, worker, limits, ledger) for worker in workers]
    for runner, worker in zip(runners, workers):
        runner.cache = state / "task-checkpoints" / (worker["worker"] + ".json")
    assignment = {task["id"]: i % 3 for i, task in enumerate(selected)}
    task_by_id = {task["id"]: task for task in selected}
    pool = Queue()
    for judge in judges:
        pool.put(judge)

    class PooledGrader:
        def __init__(self, source, targets, timeout):
            self.source, self.targets = source, targets

        def grade(self, candidate):
            judge = pool.get()
            try:
                return SpriteGrader(self.source, self.targets, cli=cli, worker=judge["worker"],
                                    checkpoint=judge["checkpoint"], python=judge["python"],
                                    limits=limits, ledger=ledger, timeout=120).grade(candidate)
            finally:
                pool.put(judge)

    def unchanged(task):
        limits.check()
        if tree_digest(snapshot(Path(task["source"]))) != task["source_sha256"]:
            raise ValueError("frozen task source changed")
        if any(digest(asdict(load(folder / GENOME_FOLDERS[name]))) != digest(asdict(genome))
               for name, genome in genomes.items()):
            raise ValueError("frozen contestant changed")

    def restore(task_id):
        task = task_by_id[task_id]
        unchanged(task)
        index = assignment[task_id]
        prepared = runners[index].prepare_task(task)  # Owns its resource lease.
        with limits.resource_lease(workers[index]["worker"]):
            cli.restore(workers[index]["worker"], prepared["checkpoint"])
            cli.prune_checkpoints(workers[index]["worker"], {workers[index]["checkpoint"], prepared["checkpoint"]})
        return True

    def execute(contestant, task, seed):
        unchanged(task)
        index = assignment[task["id"]]
        return runners[index].run(genomes[contestant["contestant"]], task,
                                  gateway=gateways[index], broker=brokers[index]["name"], transport="exec",
                                  purpose="benchmark", seed=seed, token_cap=TOKEN_CAP, timeout=TIMEOUT, max_steps=MAX_STEPS)

    contestants = [{"contestant": name, "model": MODEL, "token_cap": TOKEN_CAP, "timeout": TIMEOUT,
                    "tools": genome.tools, "fake": False} for name, genome in genomes.items()]
    write_new(marker, {"freeze_sha256": freeze_hash, "task_ids": [task["id"] for task in selected],
                       "workers": workers, "judges": judges, "brokers": brokers})
    ledger.log("benchmark_started", mode=mode_name, freeze_sha256=freeze_hash, fake=False)
    run(selected, contestants, execute, ledger, destination, restore=restore,
        frozen={"preregistered": True, "genomes_frozen": True, "preparation_budget_equal": True},
        pilot=args.pilot, grader_factory=PooledGrader, workers=3)
    try:
        rows = clean_results(destination, selected)
    except ValueError:
        result = {"complete": False, "established": False, "reason": "infrastructure/accounting errors; no claim"}
    else:
        result = {"complete": True, "summary": aggregate(rows),
                  **({"established": False, "reason": "dev-only pilot; no performance claim"}
                     if args.pilot else evaluate_win(rows, tasks))}
    result["limitations"] = ["Eight held-out tasks and three seeds form a small sample.",
                             "Public historical fixes may be present in model training data.",
                             "Model/provider nondeterminism remains; independent patch integrity review is required."]
    write_new(state / "benchmark_runs" / (mode_name + "_summary.json"), result)
    ledger.log("benchmark_completed", mode=mode_name, **result)
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    main()
