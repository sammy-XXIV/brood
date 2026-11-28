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
        script="""import subprocess,pathlib,json,sys,zipfile,shutil
root=pathlib.Path('/home/sprite/brood/.runtime/grader-venv')
if root.is_symlink() or root.resolve()!=root:raise ValueError('unsafe grader environment')
if root.exists():shutil.rmtree(root)
subprocess.run(['python3','-m','venv','--without-pip',str(root)],capture_output=True,check=True,timeout=90)
site=pathlib.Path(subprocess.check_output([str(root/'bin/python'),'-c','import sysconfig;print(sysconfig.get_path("purelib"))'],text=True).strip())
for wheel in pathlib.Path('/home/sprite/brood/.runtime/wheels').glob('*.whl'):
 if not wheel.name.endswith('-none-any.whl'):raise ValueError('pure Python wheels required')
 with zipfile.ZipFile(wheel) as archive:
  if any(name.startswith('/') or '..' in pathlib.PurePosixPath(name).parts for name in archive.namelist()):raise ValueError('unsafe wheel')
  archive.extractall(site)
r=subprocess.run([str(root/'bin/python'),'-m','pytest','--version'],capture_output=True,text=True,check=True)
if r.stdout.strip()!='pytest 8.4.2':raise ValueError('pinned pytest required')
print(json.dumps({'python':str(root/'bin/python'),'python_version':sys.version.split()[0],'pytest':r.stdout.strip(),'minimal_venv_without_pip':True}))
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
