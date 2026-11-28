from __future__ import annotations

import argparse
import json
import threading
import uuid
from pathlib import Path

from .agent import Agent, Workspace
from .delegate import clean_checkout
from .genome import load
from .ledger import Ledger
from .limits import Limits, Refused
from .llm import OpenRouter
from .sprites_adapter import Gateway


class Worker:
    def __init__(self, root: Path, genome, model, tasks: dict, ledger: Ledger, *, token_cap=12000, timeout=120,
                 spend_cap=5, allow_shell=False, execution=None, family_budget_lease=None):
        self.root=Path(root).resolve()
        self.genome,self.model,self.tasks,self.ledger=genome,model,tasks,ledger
        self.token_cap,self.timeout,self.allow_shell=token_cap,timeout,allow_shell
        self.execution=execution
        self.family_budget_lease=family_budget_lease
        self.limits=Limits(self.root/".runtime/worker-control",ledger,spend_cap=spend_cap)
        self.lock=threading.Lock()

    def run(self,task_id: str,*,dev_birth_test=False,seed=0) -> dict:
        if not self.model.is_fake and (self.execution is None or not self.execution.verified):
            raise Refused("verified execution sandbox required")
        if not self.model.is_fake and not self.family_budget_lease:
            raise Refused("external family budget allocation required")
        self.limits.check()
        if self.genome.meta["generation"]>0 and self.genome.meta["birth_score"] is None and not dev_birth_test:
            raise Refused("pending child cannot serve")
        task=self.tasks.get(task_id)
        if not task or (dev_birth_test and task.get("split")!="dev"):
            self.ledger.log("task_refused",task_id=task_id,reason="unregistered or non-dev birth task")
            raise Refused("registered task required")
        source=(self.root/task["source"]).resolve()
        if not source.is_relative_to(self.root):
            raise Refused("source outside worker")
        if not self.lock.acquire(blocking=False):
            raise Refused("worker busy")
        try:
            if not self.model.is_fake:
                self.limits.claim_worker_lease(self.family_budget_lease["id"])
            candidate=self.root/".runtime/candidates"/uuid.uuid4().hex
            clean_checkout(source,candidate)
            workspace=Workspace(candidate,task["test_command"],allow_shell=self.allow_shell,stop=self.limits.stopped,execution=self.execution)
            result=Agent(self.genome,self.model,workspace,self.ledger,self.limits).run(task["issue"],token_cap=self.token_cap,
                       timeout=self.timeout,seed=seed,task_id=task_id)
            result["candidate"]=str(candidate.relative_to(self.root))
            return result
        finally:
            self.lock.release()


def from_config(config: Path) -> Worker:
    config=Path(config).resolve()
    root=config.parent
    data=json.loads(config.read_text(encoding="utf-8"))
    if data.get("mode")=="queue":
        from .remote_run import QueuedJobs
        watch={"repo":data["watch_repo"],"gateway":data["github_gateway"]} if "watch_repo" in data and "github_gateway" in data else None
        return QueuedJobs(root,load(root/data["genome"]),Ledger(root/".runtime/events.jsonl"),watch_config=watch)
    gateway=Gateway(data["openrouter_gateway"])
    model=OpenRouter(gateway,data["model"],data["max_usd_per_million_tokens"])
    tasks=json.loads((root/data["tasks_file"]).read_text(encoding="utf-8"))
    genome=load(root/data["genome"])
    allow_shell=Path("/.sprite/api.sock").exists()
    from .execution import Bubblewrap
    execution=Bubblewrap(sudo=True).verify()
    return Worker(root,genome,model,tasks,Ledger(root/".runtime/events.jsonl"),token_cap=data["token_cap"],
                  timeout=data["timeout"],spend_cap=data["spend_cap"],allow_shell=allow_shell,execution=execution,
                  family_budget_lease=data.get("family_budget_lease"))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("task_id")
    parser.add_argument("--config",type=Path,default=Path("runtime_config.json"))
    parser.add_argument("--dev-birth-test",action="store_true")
    parser.add_argument("--seed",type=int,default=0)
    args=parser.parse_args()
    try:
        result=from_config(args.config).run(args.task_id,dev_birth_test=args.dev_birth_test,seed=args.seed)
        print(json.dumps(result))
    except Exception as error:
        print(json.dumps({"result":"refused","error":type(error).__name__}))
        raise SystemExit(1)


if __name__=="__main__":
    main()
