from __future__ import annotations

import json
import sys
import time
import re
from pathlib import Path

from .agent import Agent
from .bridge import QueuedWorkspace
from .genome import load
from .github_adapter import GitHub
from .ledger import Ledger
from .limits import Limits, Refused
from .llm import OpenRouter
from .sprites_adapter import Gateway, task_hold


class QueuedJobs:
    """Private API accepts only job IDs whose configurations the owner installed."""

    def __init__(self, root: Path, genome, ledger: Ledger, watch_config=None):
        self.root, self.genome, self.ledger = Path(root).resolve(), genome, ledger
        self.limits = Limits(self.root / ".runtime/broker-control", ledger)
        self.watch_config=watch_config

    def watch(self) -> dict:
        self.limits.check()
        if not self.watch_config:
            raise Refused("repository watcher is not configured")
        github=GitHub(Gateway(self.watch_config["gateway"]))
        repo=self.watch_config["repo"]
        issues=[{"number":item["number"],"title":item["title"],"url":item["html_url"]}
                for item in github.issues(repo) if "pull_request" not in item]
        self.ledger.log("repo_polled",repo=repo,issues=len(issues))
        return {"repo":repo,"issues":issues}

    def run(self, job_id: str):
        self.limits.check()
        if not isinstance(job_id,str) or not re.fullmatch(r"[a-f0-9]{32}", job_id):
            raise Refused("registered owner job required")
        queue = self.root / ".runtime/bridge" / job_id
        path = queue / "config.json"
        if not path.is_file() or path.is_symlink():
            raise Refused("unregistered owner job")
        config = json.loads(path.read_text())
        if config.get("agent_id") != self.genome.meta["id"] or config.get("queue") != str(queue.resolve()):
            raise Refused("job identity or queue mismatch")
        birth_dev = config.get("purpose") == "birth" and config.get("task_id") in config.get("registered_dev_ids", [])
        if self.genome.meta["parents"] and self.genome.meta["birth_score"] is None and not birth_dev:
            raise Refused("pending child cannot serve")
        with task_hold("brood-job-" + config["lease_id"], min(3600,int(config["timeout"])+60)):
            return run_job(queue, config, external_stop=self.limits.stopped)


def run_job(root: Path, config: dict, *, model=None, external_stop=lambda: False) -> dict:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(root / "events.jsonl")
    limits = Limits(root / "budget", ledger, spend_cap=config["ceiling_usd"])
    limits.claim_worker_lease(config["lease_id"])
    if (root / "result.json").exists():
        raise Refused("job already completed")
    workspace = QueuedWorkspace(root, stop=lambda:limits.stopped() or external_stop(), relay_grace=30, deadline=time.monotonic()+config["timeout"])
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
    outcome["transport"] = config.get("transport","exec")
    (root / "result.json").write_text(json.dumps(outcome), encoding="utf-8")
    return outcome


def main():
    config = json.loads(Path(sys.argv[1]).read_text())
    with task_hold("brood-job-" + config["lease_id"], min(3600, int(config["timeout"]) + 60)):
        print(json.dumps(run_job(Path(config["queue"]), config)))


if __name__ == "__main__":
    main()
