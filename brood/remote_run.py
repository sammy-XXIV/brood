from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from .agent import Agent
from .bridge import QueuedWorkspace
from .genome import load
from .ledger import Ledger
from .limits import Limits, Refused
from .llm import OpenRouter
from .sprites_adapter import Gateway, task_hold


def run_job(root: Path, config: dict, *, model=None) -> dict:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(root / "events.jsonl")
    limits = Limits(root / "budget", ledger, spend_cap=config["ceiling_usd"])
    limits.claim_worker_lease(config["lease_id"])
    if (root / "result.json").exists():
        raise Refused("job already completed")
    workspace = QueuedWorkspace(root, stop=limits.stopped, relay_grace=30, deadline=time.monotonic()+config["timeout"])
    model = model or OpenRouter(Gateway(config["gateway"]), config["model"], config["rate"])
    genome = load(Path(config["genome"]))
    if config.get("agent_id") != genome.meta["id"]:
        raise Refused("agent identity does not match authorized job")
    birth_dev = config.get("purpose") == "birth" and config["task_id"] in config.get("registered_dev_ids", [])
    if genome.meta["parents"] and genome.meta["birth_score"] is None and not birth_dev:
        raise Refused("pending child cannot serve tasks")
    agent = Agent(genome, model, workspace, ledger, limits)
    outcome = agent.run(config["issue"], token_cap=config["token_cap"], max_steps=config["max_steps"],
                        timeout=config["timeout"], seed=config["seed"], task_id=config["task_id"])
    outcome["accounted_cost_usd"] = limits.accounted_spend()
    outcome["agent"] = genome.meta["id"]
    (root / "result.json").write_text(json.dumps(outcome), encoding="utf-8")
    return outcome


def main():
    config = json.loads(Path(sys.argv[1]).read_text())
    with task_hold("brood-job-" + config["lease_id"], min(3600, int(config["timeout"]) + 60)):
        print(json.dumps(run_job(Path(config["queue"]), config)))


if __name__ == "__main__":
    main()
