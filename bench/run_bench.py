from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import time
from pathlib import Path

from .grade import Grader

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


def run(tasks: list[dict], contestants: list[dict], execute, ledger, results: Path, *, restore, frozen: dict):
    """execute runs a contestant in an isolated worker and returns a pulled clean candidate tree.

    restore must confirm the SAME initial checkpoint before every attempt.
    All callbacks are supplied by the operator's real Sprite controller.
    """
    validate_schedule(contestants)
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
        for seed in range(3):
            for task in tasks:
                grader=Grader(Path(task["source"]),task["targets"],timeout=contestants[0]["timeout"])
                for contestant in contestants:
                    started=time.monotonic()
                    row={"task_id":task["id"],"contestant":contestant["contestant"],"kind":task["kind"],"split":task["split"],"seed":seed,
                         "passed":False,"tokens":0,"seconds":0,"diff_bytes":0,"cost_usd":0,"fake":False,"error":""}
                    try:
                        if restore(task["id"]) is not True:
                            raise ValueError("checkpoint restore unconfirmed")
                        attempt=execute(contestant,task,seed)
                        if attempt.get("fake") is not False:
                            raise ValueError("fake result rejected")
                        if type(attempt["tokens"]) is not int or not 0 < attempt["tokens"] <= contestant["token_cap"]:
                            raise ValueError("invalid token accounting")
                        grade=grader.grade(Path(attempt["candidate"]))
                        row.update(passed=grade["passed"],tokens=attempt["tokens"],cost_usd=attempt["cost_usd"],diff_bytes=grade["diff_bytes"])
                    except Exception as error:
                        row["error"]=type(error).__name__
                    row["seconds"]=time.monotonic()-started
                    writer.writerow(row); stream.flush()
                    ledger.log("benchmark_run",**row)
    return aggregate(list(csv.DictReader(results.open(encoding="utf-8"))))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--summarize",type=Path,default=Path("bench/results.csv"))
    args=parser.parse_args()
    with args.summarize.open(encoding="utf-8") as stream:
        data=aggregate(list(csv.DictReader(stream)))
    print(json.dumps(data,indent=2) if data else "No live benchmark measurements. Win condition not established.")


if __name__ == "__main__":
    main()
