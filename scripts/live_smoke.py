from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path

from brood.ledger import Ledger
from brood.limits import Limits
from brood.sprites_adapter import CLI, AdapterError, connector_url
from brood.supervisor import Supervisor


def main():
    parser=argparse.ArgumentParser(description="Unscored real model/tool relay check; uses existing owned Sprites.")
    parser.add_argument("--cli",default="sprite")
    parser.add_argument("--org")
    parser.add_argument("--broker",default="brood-parent-a")
    parser.add_argument("--worker",default="brood-execution")
    args=parser.parse_args()
    cli=CLI(args.cli,args.org)
    expected_broker=json.loads(Path(".runtime/deployment.json").read_text())["sprite"]["id"]
    expected_worker=json.loads(Path(".runtime/execution.json").read_text())["id"]
    if cli.get(args.broker)["id"]!=expected_broker or cli.get(args.worker)["id"]!=expected_worker:
        raise AdapterError("resource ownership mismatch")
    ledger=Ledger(Path(".runtime/live-events.jsonl"))
    limits=Limits(Path(".runtime/live-control"),ledger)
    limits.register(args.broker); limits.register(args.worker)
    files={p.as_posix():p.read_text(encoding="utf-8") for p in Path("brood").glob("*.py")}
    cli.install_files(args.broker,files)
    cli.install_files(args.worker,files)
    cli.deny_network(args.worker)
    discovery=json.loads(cli.exec(args.broker,["curl","--fail","--silent","--max-time","20","https://api.sprites.dev/v1/gateway/list"]))
    candidate=".runtime/candidates/"+uuid.uuid4().hex
    cli.install_files(args.worker,{candidate+"/value.py":"def value(x):\n    return x + 1\n",
        candidate+"/check.py":"from value import value\nassert value(1) == 1\nassert value(0) == 1\nprint('2 checks passed')\n"})
    checkpoint=cli.checkpoint(args.worker)
    outcome=Supervisor(cli,args.broker,args.worker,limits,ledger).attempt({
        "agent_id":"parent-a","gateway":connector_url(discovery,"openrouter"),"model":"openai/gpt-4.1-mini", "rate":4,
        "genome":"genomes/parent_a","issue":"In this smoke fixture, value(x) must return 1 for x=0 and x=1. Files: value.py and check.py. Fix value.py. The run_tests tool executes python3 check.py. Run tests before marking done. This is not benchmark evidence.",
        "task_id":"infrastructure-queue-smoke","token_cap":32000,"max_steps":8,"timeout":180,"seed":0},
        checkpoint=checkpoint,candidate=candidate,test_command=["python3","check.py"])
    outcome.pop("candidate_files",None)
    ledger.log("infrastructure_smoke",benchmark_result=False,**outcome)
    print(json.dumps(outcome))
    if not outcome["tests_passed"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
