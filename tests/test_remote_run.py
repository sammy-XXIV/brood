import json
import threading
import time
from pathlib import Path

import pytest
from brood.llm import LocalFake
from brood.limits import Refused
from brood.remote_run import run_job


def test_remote_agent_uses_queue_and_cannot_reuse_allocation(tmp_path):
    model = LocalFake([{"content":json.dumps({"done":True,"lesson":"check edge cases"}),"tokens":10,"cost_usd":0}])
    config={"agent_id":"parent-a","ceiling_usd":.1,"lease_id":"a"*32,"genome":"genomes/parent_a", "issue":"fix boundary",
            "token_cap":10000,"max_steps":2,"timeout":3,"seed":0,"task_id":"dev-1"}
    output=[]
    thread=threading.Thread(target=lambda:output.append(run_job(tmp_path,config,model=model)))
    thread.start()
    deadline=time.monotonic()+3
    while not (tmp_path/"request.json").exists() and time.monotonic()<deadline:
        time.sleep(.01)
    request=json.loads((tmp_path/"request.json").read_text())
    assert request["tool"]=="run_tests"
    (tmp_path/"response.json").write_text(json.dumps({"id":request["id"],"result":{"exit_code":0}}))
    thread.join(3)
    assert output[0]["tests_passed"] and output[0]["accounted_cost_usd"]==0
    with pytest.raises(Refused):
        run_job(tmp_path,config,model=model)


def test_remote_pending_child_cannot_serve_ordinary_task(tmp_path):
    import copy
    from brood.genome import load, save
    child=copy.deepcopy(load(Path("genomes/parent_a")))
    child.meta.update(id="child-one",parents=["parent-a","parent-b"],generation=1,birth_score=None)
    save(child,tmp_path/"child")
    config={"agent_id":"child-one","ceiling_usd":.1,"lease_id":"b"*32,"genome":str(tmp_path/"child"),
            "task_id":"heldout-1","timeout":1}
    with pytest.raises(Refused,match="pending child"):
        run_job(tmp_path/"queue",config,model=LocalFake([]))
