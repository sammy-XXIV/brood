from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import datetime,timezone
from pathlib import Path

from brood.genome import Genome,validate
from brood.limits import Refused
from .make_tasks import validate_manifest


def original(identifier: str,name: str,prompt: str,tools: list[dict]) -> Genome:
    return validate(Genome(prompt,[dict(tool) for tool in tools],"",{"id":identifier,"name":name,"parents":[],"generation":0,
        "born_at":datetime.now(timezone.utc).isoformat(),"sprite_url":"","birth_score":None,"mutation":""}))


def baseline(tools: list[dict]) -> Genome:
    return original("baseline","Baseline","Fix the Python issue using the available tools. Verify the tests and preserve existing behavior.",tools)


def control(model,dev: list[dict],tools: list[dict],preparation_token_cap: int,limits,ledger,*,parents=None) -> Genome:
    if not dev or any(task.get("split")!="dev" for task in dev):
        raise ValueError("control preparation accepts dev tasks only")
    if parents is not None:
        if len(parents)!=2 or parents[0].meta['id']==parents[1].meta['id']:
            raise ValueError('two distinct parent genomes required')
        payload={'parents':[{'prompt':validate(p).prompt,'tools':p.tools,'memory':p.memory} for p in parents]}
    else:
        payload=[{key:task[key] for key in ("id","kind","issue")} for task in dev]
    messages=[{"role":"system","content":"Write one specialist system prompt for a Python coding agent, at most 4000 characters. Use the supplied dev experience to choose its reasoning style. Return the prompt text only. Do not solve tasks."},
              {"role":"user","content":json.dumps(payload)}]
    context_bound=len(json.dumps(messages).encode())+32
    if not model.is_fake and context_bound>=preparation_token_cap:
        raise Refused("matched preparation budget cannot fit control context")
    output_cap=min(1200,preparation_token_cap-context_bound) if not model.is_fake else min(1200,preparation_token_cap)
    reservation=limits.reserve_spend(model.reserve_cost(context_bound+output_cap))
    reply=model.complete(messages,output_cap)
    limits.settle_spend(reservation,reply["cost_usd"])
    if type(reply["tokens"]) is not int or not 0<reply["tokens"]<=preparation_token_cap:
        raise Refused("control exceeded matched preparation budget")
    genome=original("control","Control",reply["content"],tools)
    ledger.log("control_prepared",calls=1,tokens=reply["tokens"],preparation_token_cap=preparation_token_cap,cost_usd=reply["cost_usd"],fake=model.is_fake)
    return genome


def freeze(genomes: dict,tasks: list[dict],model: str,token_cap: int,timeout: int,path: Path):
    if set(genomes)!={"Parent A","Parent B","Child","Control","Baseline"}:
        raise ValueError("five contestants required")
    validate_manifest(tasks)
    child=genomes["Child"]
    if child.meta["birth_score"] is None or len(child.meta["parents"])!=2:
        raise ValueError("approved child required")
    tools=genomes["Parent A"].tools
    if any(validate(genome).tools!=tools for genome in genomes.values()):
        raise ValueError("equal tools required")
    def digest(value):
        return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",", ":")).encode()).hexdigest()
    record={"at":datetime.now(timezone.utc).isoformat(),"model":model,"token_cap":token_cap,"timeout":timeout,
            "manifest_sha256":digest(tasks),"genome_hashes":{name:digest(asdict(genome)) for name,genome in genomes.items()}}
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("x",encoding="utf-8") as output:
        output.write(json.dumps(record,indent=2))
    return record
