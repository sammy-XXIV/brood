from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from brood.ledger import Ledger
from brood.limits import Limits
from brood.sprites_adapter import CLI, AdapterError


def prepare(cli, name: str, record: Path, base_record: Path, limits, *, wheels=Path(".runtime/wheels")):
    if not name.startswith("brood-"):
        raise ValueError("project worker name required")
    limits.register(name)
    with limits.resource_lease(name):
        if record.exists():
            resource=cli.get(name)
            if resource["id"]!=json.loads(record.read_text())["id"]:
                raise AdapterError("worker ownership mismatch")
            if not base_record.exists():
                raise AdapterError("existing worker has no verified clean base")
            previous=json.loads(base_record.read_text())
            if previous["id"]!=resource["id"]:
                raise AdapterError("clean base ownership mismatch")
            cli.restore(name,previous["checkpoint"])
            cli.prune_checkpoints(name,{previous["checkpoint"]})
        else:
            resource=cli.create(name)
            record.parent.mkdir(parents=True,exist_ok=True)
            record.write_text(json.dumps({"id":resource["id"],"name":name},indent=2))
        cli.deny_network(name)
        modules={p.as_posix():p.read_text(encoding="utf-8") for folder in ("brood","bench") for p in Path(folder).glob("*.py")}
        cli.install_files(name,modules)
        packages={".runtime/wheels/"+p.name:p.read_bytes() for p in wheels.glob("*.whl")}
        if not packages:
            raise ValueError("download pinned pytest wheels on the operator computer first")
        cli.install_bytes(name,packages)
        script="""import subprocess,pathlib,json,sys
root=pathlib.Path('/home/sprite/brood/.runtime/grader-venv')
commands=[['python3','-m','venv',str(root)],[str(root/'bin/python'),'-m','pip','--disable-pip-version-check','install','--no-index','--find-links','/home/sprite/brood/.runtime/wheels','pytest==8.4.2']]
for argv in commands:
 r=subprocess.run(argv,capture_output=True,text=True,timeout=90)
 if r.returncode: raise SystemExit('offline environment setup failed')
r=subprocess.run([str(root/'bin/python'),'-m','pytest','--version'],capture_output=True,text=True,check=True)
print(json.dumps({'python':str(root/'bin/python'),'python_version':sys.version.split()[0],'pytest':r.stdout.strip()}))
"""
        environment=json.loads(cli.exec(name,["python3","-c",script],timeout=220))
        checkpoint=cli.checkpoint(name)
        cli.prune_checkpoints(name,{checkpoint})
        result={"worker":name,"id":resource["id"],"checkpoint":checkpoint,**environment,
                "wheel_sha256":{p:hashlib.sha256(v).hexdigest() for p,v in packages.items()}}
        base_record.write_text(json.dumps(result,indent=2))
        return result


def main():
    parser=argparse.ArgumentParser(description="Prepare an owned, unlabelled, denied-network pytest worker.")
    parser.add_argument("--cli",default="sprite");parser.add_argument("--org")
    parser.add_argument("--name",required=True)
    parser.add_argument("--record",type=Path,required=True)
    parser.add_argument("--base-record",type=Path,required=True)
    args=parser.parse_args()
    cli=CLI(args.cli,args.org)
    ledger=Ledger(Path(".runtime/live-events.jsonl"))
    result=prepare(cli,args.name,args.record,args.base_record,Limits(Path(".runtime/live-control"),ledger))
    print(json.dumps(result))


if __name__=="__main__":main()
