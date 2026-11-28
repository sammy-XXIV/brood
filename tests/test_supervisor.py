import json
import threading
import pytest

from brood.ledger import Ledger
from brood.limits import Limits
from brood.supervisor import Supervisor


@pytest.mark.parametrize("transport",["exec","https"])
def test_supervisor_restores_relays_and_settles_only_confirmed_accounting(tmp_path,transport):
    class FakeCLI:
        def __init__(self):
            self.calls=[]
            self.response=threading.Event()
        def restore(self,*args): self.calls.append("restore")
        def prune_checkpoints(self,*args): self.calls.append("prune")
        def deny_network(self,*args): self.calls.append("deny")
        def install_files(self,name,files):
            self.calls.append("install")
            if any(p.endswith("response.json") for p in files): self.response.set()
        def bridge_reply(self,name,path,content): self.install_files(name,{path:content})
        def exec(self,*args,**kwargs):
            assert self.response.wait(3)
            return json.dumps({"agent":"parent-a","task_id":"dev", "run_id":"parent-run", "tests_passed":False,"tests_ran":True,"test_exit_code":1,"fake":False,"accounted_cost_usd":.001,"result":"failed"})
        def private_post(self,name,route,body,**kwargs):
            assert route=="/task" and set(body)=={"task_id"} and len(body["task_id"])==32
            return json.loads(self.exec())
        def bridge_request(self,*args):
            return {"id":"a"*32,"tool":"run_tests","args":{},"timeout":1}
        def execute_tool(self,*args):
            self.calls.append("tool")
            return {"id":"a"*32,"result":{"exit_code":1}}
        def artifact(self,*args): return {"value.py":"eCA9IDEK"}
    cli=FakeCLI()
    ledger=Ledger(tmp_path/"events")
    limits=Limits(tmp_path/"limits",ledger)
    limits.register("brood-parent-a")
    result=Supervisor(cli,"brood-parent-a","brood-worker",limits,ledger).attempt(
        {"agent_id":"parent-a","transport":transport,"token_cap":1000,"rate":4,"timeout":3,"task_id":"dev"},checkpoint="v1",
        candidate=".runtime/candidates/"+"b"*32,test_command=["python3","-m","pytest"])
    assert result["result"]=="failed" and cli.calls[:3]==["restore","prune","deny"]
    assert cli.calls.count("tool")==1 and limits.accounted_spend()==.001
    assert cli.calls.count("restore")==2
    from brood.genome import load
    from brood.delegate import delegate, VerifiedPatch
    from brood.github_adapter import LocalFake
    from pathlib import Path
    import copy
    parent=load(Path("genomes/parent_a")); child=copy.deepcopy(parent)
    child.meta.update(id="child-one",parents=["parent-a","parent-b"],generation=1,birth_score=1)
    limits.reserve_birth("child-one"); limits.finish_birth("child-one",True)
    github=LocalFake()
    delegated=delegate(result,parent,child,{"id":"dev","repo":"demo/repo","base":"main","base_sha":"a"*40,"issue":"Fix"},
        lambda _: {"result":"solved","tests_passed":True},lambda _:VerifiedPatch("a"*40,{"value.py":"x=1"}),github,limits,ledger)
    assert delegated["tests_passed"] and len(github.prs)==1


def test_pending_broker_cannot_serve_tasks(tmp_path):
    import pytest
    from brood.limits import Refused
    ledger=Ledger(tmp_path/"events"); limits=Limits(tmp_path/"limits",ledger)
    limits.reserve_birth("brood-child")
    with pytest.raises(Refused):
        Supervisor(None,"brood-child","worker",limits,ledger).attempt({},checkpoint="v1",candidate="x",test_command=[])


def test_resource_lease_excludes_concurrent_attempts_and_releases(tmp_path):
    import pytest
    from brood.limits import Refused
    ledger=Ledger(tmp_path/"events"); limits=Limits(tmp_path/"limits",ledger)
    with limits.resource_lease("brood-worker"):
        with pytest.raises(Refused):
            with Limits(tmp_path/"limits",ledger).resource_lease("brood-worker"):
                pass
    with limits.resource_lease("brood-worker"):
        pass


def test_kill_during_running_command_refuses_success_and_restores_worker(tmp_path):
    import pytest
    import time
    from brood.limits import Refused
    ledger=Ledger(tmp_path/"events"); limits=Limits(tmp_path/"limits",ledger)
    limits.register("brood-parent-a")
    release=threading.Event()
    class KillingCLI:
        restores=0
        late_execution=False
        def restore(self,*args):
            self.restores+=1
            self.late_execution=False
            if self.restores>1: release.set()
        def deny_network(self,*args): pass
        def prune_checkpoints(self,*args): pass
        def install_files(self,*args): pass
        def bridge_reply(self,*args): pass
        def exec(self,*args,**kwargs):
            release.wait(2)
            return json.dumps({"agent":"parent-a","task_id":"dev","fake":False,"accounted_cost_usd":0,"result":"solved"})
        def bridge_request(self,*args):
            return {"id":"a"*32,"tool":"shell","args":{"argv":["sleep","20"]},"timeout":30}
        def execute_tool(self,*args):
            limits.kill()
            release.wait(2)
            self.late_execution=True
            return {"id":"a"*32,"result":{"exit_code":0}}
    cli=KillingCLI(); started=time.monotonic()
    with pytest.raises(Refused):
        Supervisor(cli,"brood-parent-a","brood-worker",limits,ledger).attempt(
            {"agent_id":"parent-a","task_id":"dev","timeout":3,"token_cap":1000,"rate":4},
            checkpoint="v1",candidate=".runtime/candidates/"+"b"*32,test_command=["python3"])
    assert time.monotonic()-started<1
    assert cli.restores==3
    assert cli.late_execution is False
    assert not any(e["event"]=="task_result" for e in ledger.read())
    assert limits.accounted_spend()==.004
