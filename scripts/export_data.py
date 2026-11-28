from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from brood.genome import load
from brood.ledger import Ledger, redact
from bench.run_bench import aggregate

ROOT=Path(__file__).resolve().parents[1]


def export(genomes: Path, ledger: Ledger, results: Path, output: Path, *, killed=False, simulation=False):
    family=[]
    for meta in Path(genomes).rglob("meta.json"):
        genome=load(meta.parent)
        family.append(genome.meta)
    rows=list(csv.DictReader(results.open(encoding="utf-8"))) if results.exists() else []
    data={"updated_at":datetime.now(timezone.utc).isoformat(),"simulation":simulation,"killed":killed,
          "family":family,"results":aggregate(rows),"attempts":len(rows),"events":ledger.read()[-80:],
          "claim":"Not established: no complete live held-out benchmark."}
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(redact(data),indent=2,allow_nan=False),encoding="utf-8")
    return data


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--genomes",type=Path,default=ROOT/"genomes")
    parser.add_argument("--ledger",type=Path,default=ROOT/".runtime/events.jsonl")
    parser.add_argument("--results",type=Path,default=ROOT/"bench/results.csv")
    parser.add_argument("--output",type=Path,default=ROOT/"web/data.json")
    args=parser.parse_args()
    export(args.genomes,Ledger(args.ledger),args.results,args.output,killed=(args.ledger.parent/"KILL").exists())


if __name__=="__main__":
    main()
