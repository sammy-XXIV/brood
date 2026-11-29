from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import time
import math
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from pathlib import Path

from .grade import Grader
from .make_tasks import validate_manifest

CONTESTANTS = {"Parent A", "Parent B", "Child", "Control", "Baseline"}
FIELDS = ["task_id","contestant","kind","split","seed","passed","tokens","seconds","diff_bytes","cost_usd","fake","error"]


def validate_schedule(contestants: list[dict]):
    if {r["contestant"] for r in contestants} != CONTESTANTS or len(contestants) != 5:
        raise ValueError("five distinct contestants required")
    for key in ("model", "token_cap", "timeout", "tools"):
        if any(row[key] != contestants[0][key] for row in contestants):
            raise ValueError("unequal contestant " + key)
    if any(r.get("fake") is not False for r in contestants):
        raise ValueError("fake contestants cannot produce benchmark evidence")


def truth(value):
    return value is True or value == "True"


def aggregate(rows: list[dict]) -> dict:
    grouped = {}
    for row in rows:
        if row["split"] != "heldout" or truth(row.get("fake", False)):
            continue
        for kind in (row["kind"], "Overall"):
            grouped.setdefault((row["contestant"],kind),{}).setdefault(int(row["seed"]),[]).append(int(truth(row["passed"])))
    result = {}
    for (contestant,kind), seeds in grouped.items():
        rates = [statistics.mean(values) for values in seeds.values()]
        result.setdefault(contestant,{})[kind] = {"mean":statistics.mean(rates),"min":min(rates),"max":max(rates),"runs":len(rates)}
    return result


def run(tasks: list[dict], contestants: list[dict], execute, ledger, results: Path, *, restore, frozen: dict, pilot=False, grader_factory=None, workers=1):
    """execute runs a contestant in an isolated worker and returns a pulled clean candidate tree.

    restore must confirm the SAME initial checkpoint before every attempt.
    All callbacks are supplied by the operator's real Sprite controller.
    With multiple workers, tasks[i::workers] stay on one thread per group;
    callbacks must support concurrent independent groups (one Sprite per group).
    """
    if type(workers) is not int or not 1 <= workers <= 3:
        raise ValueError("workers must be an integer from 1 to 3")
    validate_schedule(contestants)
    validate_manifest(tasks,pilot=pilot)
    if not frozen.get("preregistered") or not frozen.get("genomes_frozen") or not frozen.get("preparation_budget_equal"):
        raise ValueError("benchmark preparation gates incomplete")
    results = Path(results)
    results.parent.mkdir(parents=True, exist_ok=True)
    existing = list(csv.DictReader(results.open())) if results.exists() else []
    if existing:
        raise ValueError("results already contain attempts; never rerun or overwrite scored trials")
    with results.open("w", newline="",encoding="utf-8") as stream:
        writer=csv.DictWriter(stream,fieldnames=FIELDS)
        writer.writeheader(); stream.flush()
        output_lock = Lock()
        def run_group(group):
            for task in group:
                grader=(grader_factory or Grader)(Path(task["source"]),task["targets"],timeout=contestants[0]["timeout"])
                for seed in range(3):
                    for contestant in contestants:
                        started=time.monotonic()
                        execution_seconds=0
                        row={"task_id":task["id"],"contestant":contestant["contestant"],"kind":task["kind"],"split":task["split"],"seed":seed,
                             "passed":False,"tokens":0,"seconds":0,"diff_bytes":0,"cost_usd":0,"fake":False,"error":""}
                        try:
                            if restore(task["id"]) is not True:
                                raise ValueError("checkpoint restore unconfirmed")
                            execution_started=time.monotonic()
                            attempt=execute(contestant,task,seed)
                            execution_seconds=time.monotonic()-execution_started
                            if attempt.get("fake") is not False:
                                row["fake"]=True
                                raise ValueError("fake result rejected")
                            if type(attempt["tokens"]) is not int or not 0 < attempt["tokens"] <= contestant["token_cap"]:
                                raise ValueError("invalid token accounting")
                            duration=attempt["seconds"]
                            if type(duration) not in (int,float) or not math.isfinite(duration) or not 0<=duration<=execution_seconds+1:
                                raise ValueError("invalid agent clock")
                            execution_seconds=duration
                            row.update(tokens=attempt["tokens"],cost_usd=attempt["cost_usd"])
                            grade=grader.grade(Path(attempt["candidate"]))
                            expired=execution_seconds>contestant["timeout"]
                            row.update(passed=grade["passed"] and not expired,diff_bytes=grade["diff_bytes"])
                            if expired:
                                row["error"]="task_timeout"
                        except Exception as error:
                            row["error"]=type(error).__name__
                        row["seconds"]=execution_seconds
                        with output_lock:
                            writer.writerow(row); stream.flush()
                            ledger.log("benchmark_run",**row)

        if workers == 1:
            run_group(tasks)
        else:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = [executor.submit(run_group, tasks[i::workers]) for i in range(workers)]
                for future in futures:
                    future.result()
    return aggregate(list(csv.DictReader(results.open(encoding="utf-8"))))


def evaluate_win(rows: list[dict],manifest: list[dict]) -> dict:
    validate_manifest(manifest)
    expected={(task["id"],contestant,seed) for task in manifest for contestant in CONTESTANTS for seed in range(3)}
    keys=[(row["task_id"],row["contestant"],int(row["seed"])) for row in rows]
    if set(keys)!=expected or len(keys)!=len(expected) or any(truth(r.get("fake",False)) for r in rows):
        return {"established":False,"reason":"incomplete or fake benchmark; no claim"}
    if any(row.get("error","") not in ("","task_timeout") for row in rows):
        return {"established":False,"reason":"infrastructure or accounting errors prevent a fair comparison"}
    summary=aggregate(rows)
    try:
        child=summary["Child"]
        higher=all(child["Overall"]["mean"]>summary[name]["Overall"]["mean"] for name in ("Parent A","Parent B","Control"))
        mixed=all(child["Mixed"]["mean"]>=summary[name]["Mixed"]["mean"] for name in CONTESTANTS)
        won=higher and mixed
    except KeyError:
        won=False
    return {"established":won,"reason":"preregistered condition met" if won else "preregistered condition not met"}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--summarize",type=Path,default=Path("bench/results.csv"))
    args=parser.parse_args()
    with args.summarize.open(encoding="utf-8") as stream:
        data=aggregate(list(csv.DictReader(stream)))
    print(json.dumps(data,indent=2) if data else "No live benchmark measurements. Win condition not established.")


if __name__ == "__main__":
    main()
