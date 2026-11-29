from __future__ import annotations

import base64
import hashlib
import json
import uuid
from pathlib import Path

from bench.grade import snapshot,suite_mark_expression
from .genome import validate
from .mating import fingerprint
from .sprites_adapter import install_path,safe_name
from .supervisor import Supervisor


def tree_digest(files: dict[str,bytes]) -> str:
    hashes={name:hashlib.sha256(content).hexdigest() for name,content in files.items()}
    return hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()


class LiveRunner:
    """Owned execution workspace, checkpoint cache, and token-free model dispatch."""

    def __init__(self, cli, root: Path, execution: dict, limits, ledger):
        self.cli,self.root,self.execution,self.limits,self.ledger=cli,Path(root),execution,limits,ledger
        self.cache=self.root/'.runtime/task-checkpoints'/(safe_name(execution['worker'])+'.json')
        legacy=self.root/'.runtime/task-checkpoint.json'
        if not self.cache.exists() and legacy.exists():
            previous=json.loads(legacy.read_text())
            if previous.get('worker_id')==execution['id']:
                self.cache.parent.mkdir(parents=True,exist_ok=True)
                self.cache.write_text(json.dumps(previous,indent=2))

    def prepare_task(self,task: dict) -> dict:
        self.limits.check()
        files=snapshot(Path(task["source"]))
        digest=tree_digest(files)
        if task.get("source_sha256",digest)!=digest:
            raise ValueError("frozen task source changed")
        if self.cache.exists():
            cached=json.loads(self.cache.read_text())
            if (cached.get("worker_id")==self.execution["id"] and cached.get("task_id")==task["id"]
                    and cached.get("source_sha256")==digest):
                inventory=self.cli.api("GET",f"/v1/sprites/{self.execution['worker']}/checkpoints")
                if any(row.get("id")==cached["checkpoint"] for row in inventory):
                    return cached
        worker=self.execution["worker"];base=self.execution["checkpoint"]
        with self.limits.resource_lease(worker):
            self.cli.restore(worker,base)
            self.cli.prune_checkpoints(worker,{base})
            candidate=".runtime/candidates/"+uuid.uuid4().hex
            self.cli.install_bytes(worker,{candidate+"/"+name:content for name,content in files.items()})
            marker={"task_id":task["id"],"source_sha256":digest,"candidate":candidate}
            self.cli.install_files(worker,{".runtime/current-task.json":json.dumps(marker)})
            checkpoint=self.cli.checkpoint(worker)
            record={**marker,"checkpoint":checkpoint,"worker_id":self.execution["id"]}
            self.cache.parent.mkdir(parents=True,exist_ok=True)
            self.cache.write_text(json.dumps(record,indent=2))
            self.ledger.log("task_checkpoint_prepared",task_id=task["id"],checkpoint=checkpoint,source_sha256=digest)
            return record

    def run(self, genome, task: dict, *, gateway: str, broker="brood-parent-a", transport="exec",
            seed=0,token_cap=32000,timeout=180,max_steps=20,purpose="task",registered_dev_ids=()) -> dict:
        validate(genome)
        if task.get("split")=="heldout" and purpose!="benchmark":
            raise ValueError("held-out tasks are scoring only")
        if purpose=="birth" and (task.get("split")!="dev" or task["id"] not in registered_dev_ids):
            raise ValueError("birth accepts registered dev tasks only")
        prepared=self.prepare_task(task)
        folder=".runtime/frozen_genomes/"+fingerprint(genome)
        self.cli.install_files(broker,{folder+"/prompt.md":genome.prompt,folder+"/memory.md":genome.memory,
            folder+"/tools.json":json.dumps(genome.tools),folder+"/meta.json":json.dumps(genome.meta)})
        # Import the installed runner first; make subprocesses import this checkout.
        expression=suite_mark_expression(snapshot(Path(task['source'])))
        test_args=['-q','-o','addopts=']+(['-m',expression] if expression is not None else [])
        bootstrap="import os,sys,pytest; p=os.getcwd(); sys.path[:0]=[p+'/src',p]; os.environ['PYTHONPATH']=p+'/src:'+p; raise SystemExit(pytest.main("+repr(test_args)+"))"
        result=Supervisor(self.cli,broker,self.execution["worker"],self.limits,self.ledger).attempt({
            "agent_id":genome.meta["id"],"gateway":gateway,"model":"openai/gpt-4.1-mini","rate":4,
            "genome":"/home/sprite/brood/"+folder,"issue":task["issue"],"task_id":task["id"],"purpose":purpose,
            "registered_dev_ids":list(registered_dev_ids),"token_cap":token_cap,"timeout":timeout,"max_steps":max_steps,
            "seed":seed,"transport":transport,"clean_base_checkpoint":self.execution["checkpoint"]},
            checkpoint=prepared["checkpoint"],candidate=prepared["candidate"],
            test_command=[self.execution["python"],"-I","-c",bootstrap])
        destination=self.root/".runtime/attempts"/result["run_id"]
        destination.mkdir(parents=True,exist_ok=False)
        files=result.pop("candidate_files")
        total=0
        for name,encoded in files.items():
            install_path(name)
            content=base64.b64decode(encoded,validate=True)
            total+=len(content)
            if total>8_000_000:
                raise ValueError("candidate artifact oversized")
            path=destination/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(content)
        result["candidate"]=str(destination)
        result['genome_sha256']=folder.rsplit('/',1)[-1]
        (destination.parent/(result["run_id"]+".json")).write_text(json.dumps(result,indent=2))
        return result
