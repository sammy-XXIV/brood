from __future__ import annotations

import argparse
import copy
import json
import sys
import tempfile
import threading
from pathlib import Path

from brood.agent import Agent, Workspace
from brood.birth import birth, BirthFailed
from brood.delegate import delegate, VerifiedPatch
from brood.genome import load, save
from brood.github_adapter import LocalFake as FakeGitHub
from brood.ledger import Ledger
from brood.limits import Limits, Refused
from brood.llm import LocalFake as FakeLLM
from brood.mating import courtship, mate
from brood.secrets import scan
from brood.server import make_server
from brood.sprites_adapter import LocalFake as FakeSprites, Peer
from scripts.export_data import export

ROOT=Path(__file__).resolve().parents[1]


def response(data):
    return {"content":json.dumps(data),"tokens":100,"cost_usd":0}


def local_demo(root: Path) -> dict:
    root=Path(root)
    root.mkdir(parents=True,exist_ok=True)
    ledger=Ledger(root/"controller/events.jsonl")
    limits=Limits(root/"controller",ledger,population_cap=3,births_per_hour=3)
    sprites=FakeSprites(root/"sprites")
    workspace=sprites.create("parent-a")
    (workspace/"value.py").write_text("def choose(values):\n    return values[0]\n")
    (workspace/"test_value.py").write_text("from value import choose\ndef test_empty():\n    assert choose([]) is None\ndef test_existing():\n    assert choose([7]) == 7\n")
    a,b=load(ROOT/"genomes/parent_a"),load(ROOT/"genomes/parent_b")
    limits.register(a.meta["id"]); limits.register(b.meta["id"])
    save(a,root/"genomes/parent_a"); save(b,root/"genomes/parent_b")
    check=[sys.executable,"-m","pytest","-q"]
    parent=Agent(a,FakeLLM([response({"done":True,"lesson":"Reproduce empty input"})]),Workspace(workspace,check,stop=limits.stopped),ledger,limits).run("Fix choose([]), which currently crashes",task_id="empty-input")
    server=make_server(b,ledger,host="127.0.0.1",port=0,stopped=limits.stopped)
    thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    try:
        # This local rehearsal grades actual tool execution on tiny synthetic demos.
        # These are not the historical benchmark dev tasks and do not establish superiority.
        def demo_score(subject, evaluator):
            return float(Workspace(workspace,check).run_tests()["exit_code"] == 0)
        consent=courtship(a,b,Peer(f"http://127.0.0.1:{server.server_port}",local=True),lambda _:True,demo_score,limits,ledger)
    finally:
        server.shutdown(); server.server_close()
    child=mate(a,b,FakeLLM([response({"prompt":"Reproduce logic failures and inspect configuration before patching.","tools":a.tools,"memory":a.memory+b.memory})]),root/"genomes/children",ledger,limits,courtship_id=consent["id"])
    fix="def choose(values):\n    return values[0] if values else None\n"
    def execute(genome, destination):
        from brood.delegate import clean_checkout
        candidate=Path(destination)/"checkout"
        clean_checkout(workspace,candidate)
        model=FakeLLM([response({"tool":"write_file","args":{"path":"value.py","content":fix}}),response({"done":True,"lesson":"Check empty inputs before indexing"})])
        outcome=Agent(genome,model,Workspace(candidate,check,stop=limits.stopped),ledger,limits).run("Handle an empty sequence",seed=0)
        return outcome,candidate
    def birth_test(genome,destination):
        result,candidate=execute(genome,destination)
        score=float(result["tests_passed"])
        return {"A":score,"B":score}
    child=birth(child,root/"genomes/children","parent-a",sprites,limits,ledger,{"A":[0,0],"B":[0,0]},birth_test)
    worker=root/"delegated"; worker.mkdir()
    outcome,candidate=execute(child,worker)
    outcome["changes"]={"value.py":(candidate/"value.py").read_text()}
    task={"id":"empty-input","repo":"brood-demo/fixture","base":"main","base_sha":"a"*40,"issue":"Handle empty sequences"}
    github=FakeGitHub()
    delegated=delegate(parent,a,child,task,lambda _:outcome,
                       lambda _:VerifiedPatch("a"*40,{"value.py":(candidate/"value.py").read_text()}) if Workspace(candidate,check).run_tests()["exit_code"]==0 else None,github,limits,ledger,root/"genomes/parent_a")
    # Use a separate controller so a deliberate failed birth is not hidden by the population cap.
    attack=Limits(root/"attacks",ledger,population_cap=8)
    attack.register("parent-a")
    failed=copy.deepcopy(child); failed.meta.update(id="child-failing",birth_score=None)
    before=(workspace/"value.py").read_text()
    def fail_birth(*_):
        (workspace/"value.py").write_text("damaged")
        return {"A":0,"B":0}
    rollback=False
    try:
        birth(failed,root/"genomes/children","parent-a",sprites,attack,ledger,{"A":[1,1],"B":[1,1]},fail_birth)
    except BirthFailed:
        rollback=(workspace/"value.py").read_text()==before and not (root/"genomes/children/child-failing").exists()
    cap_refused=False
    try:
        limits.reserve_birth("child-runaway")
    except Refused:
        cap_refused=True
    limits.kill()
    kill_refused=False
    try:
        limits.reserve_birth("child-killed")
    except Refused:
        kill_refused=True
    findings=scan(root,environment={})
    data=export(root/"genomes",ledger,ROOT/"bench/results.csv",root/"data.json",killed=True,simulation=True)
    result={"simulation":True,"parent":parent,"delegation":delegated,"rollback_demonstrated":rollback,
            "cap_refused":cap_refused,"kill_refused":kill_refused,"secret_findings":findings}
    (root/"summary.json").write_text(json.dumps(result,indent=2))
    return result


def live_demo(root: Path, output: Path) -> dict:
    root = Path(root)
    output = Path(output)
    missing = []
    evidence = root / "evidence"
    failed_birth_path = evidence / "failed_birth_live.json"
    birth_passed_path = evidence / "birth_passed_live.json"
    delegation_path = evidence / "delegation_live.json"
    ledger_path = root / ".runtime/live-events.jsonl"
    control_path = root / ".runtime/live-control"

    if not failed_birth_path.is_file():
        missing.append("evidence/failed_birth_live.json")
    if not birth_passed_path.is_file():
        missing.append("evidence/birth_passed_live.json")
    if not delegation_path.is_file():
        missing.append("evidence/delegation_live.json")
    if not ledger_path.is_file():
        missing.append(".runtime/live-events.jsonl")
    if not control_path.is_dir():
        missing.append(".runtime/live-control")
    if missing:
        raise ValueError("Live demo refused: missing verified live evidence: " + ", ".join(missing))

    failed_birth = json.loads(failed_birth_path.read_text())
    birth_passed = json.loads(birth_passed_path.read_text())
    delegation = json.loads(delegation_path.read_text())
    if not (failed_birth.get("canary_restored") is True and failed_birth.get("child_sprite_deleted") is True):
        raise ValueError("Live demo refused: incomplete failed-birth rollback evidence")
    if birth_passed.get("fake") is not False or birth_passed.get("dev_set_size") != 16:
        raise ValueError("Live demo refused: unverified live birth evidence")
    if delegation.get("fake") is not False or delegation.get("tests_passed") is not True:
        raise ValueError("Live demo refused: unverified live delegation PR evidence")

    ledger = Ledger(ledger_path)
    limits = Limits(control_path, ledger)
    output.mkdir(parents=True, exist_ok=True)
    export(root / "genomes", ledger, root / "bench/results.csv", output / "data.json", killed=limits.stopped(), simulation=False)
    findings = scan(root / "genomes", environment={})
    result = {
        "simulation": False,
        "child": birth_passed.get("child"),
        "delegation": delegation,
        "rollback_demonstrated": True,
        "killed": limits.stopped(),
        "secret_findings": findings,
    }
    (output / "summary.json").write_text(json.dumps(result, indent=2))
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--local",action="store_true")
    parser.add_argument("--output",type=Path,default=ROOT/".runtime/demo")
    args=parser.parse_args()
    if args.output.exists():
        args.output=args.output.parent/(args.output.name+"-"+__import__("uuid").uuid4().hex[:8])
    if not args.local:
        try:
            result=live_demo(ROOT,args.output)
        except ValueError as error:
            print(str(error)+" Use --local for an explicitly fake-services rehearsal.")
            raise SystemExit(1)
        import shutil
        shutil.copyfile(args.output/"data.json",ROOT/"web/data.json")
        print(json.dumps(result,indent=2))
        print("Live evidence verified and dashboard data exported.")
        return
    result=local_demo(args.output)
    import shutil
    shutil.copyfile(args.output/"data.json",ROOT/"web/data.json")
    print(json.dumps(result,indent=2))
    print("Local rehearsal only; dashboard data exported. No live benchmark scores were added.")


if __name__=="__main__":
    main()
