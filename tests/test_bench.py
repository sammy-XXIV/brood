import csv
import json
import shutil
import sys
from pathlib import Path

import pytest
from bench.grade import Grader
from bench.make_tasks import validate_manifest, materialize
from bench.run_bench import aggregate, validate_schedule, run


def fixture_repo(path):
    path.mkdir()
    (path / "value.py").write_text("def value(x):\n    return x + 1\n")
    (path / "test_value.py").write_text("from value import value\ndef test_target():\n    assert value(1) == 1\ndef test_existing():\n    assert value(0) == 1\n")


def test_grader_requires_failed_case_to_pass_not_skip(tmp_path):
    source=tmp_path/"source"; fixture_repo(source)
    grader=Grader(source,["test_value.py"],python=sys.executable)
    (source/"value.py").write_text("def value(x):\n    if x == 1:\n        import pytest\n        pytest.skip('not fixed')\n    return 1\n")
    assert grader.grade(source)["passed"] is False


def test_grader_requires_fail_to_pass_and_no_regression(tmp_path):
    source = tmp_path / "source"
    fixture_repo(source)
    grader = Grader(source, ["test_value.py::test_target"], python=sys.executable)
    assert grader.baseline.target_red
    assert not grader.grade(source)["passed"]
    candidate = tmp_path / "candidate"
    shutil.copytree(source, candidate)
    (candidate / "value.py").write_text("def value(x):\n    return 1\n")
    assert grader.grade(candidate)["passed"]
    (candidate / "value.py").write_text("def value(x):\n    return x\n")
    assert not grader.grade(candidate)["passed"]


def test_grader_preserves_frozen_default_marker_selection(tmp_path):
    source=tmp_path/'source';fixture_repo(source)
    (source/'pyproject.toml').write_text('[tool.pytest.ini_options]\naddopts = "-m \'not stress\'"\nmarkers = ["stress: opt-in stress tests"]\n')
    with (source/'test_value.py').open('a') as stream:
        stream.write('\nimport pytest\n@pytest.mark.stress\ndef test_stress():\n    raise AssertionError("opt-in stress test")\n')
    grader=Grader(source,['test_value.py::test_target'],python=sys.executable)
    (source/'value.py').write_text('def value(x):\n    return 1\n')
    assert grader.grade(source)['passed'] is True
    # A candidate cannot change which baseline tests the controller selects.
    (source/'pyproject.toml').write_text('[tool.pytest.ini_options]\naddopts = "-m stress"\nmarkers = ["stress: opt-in stress tests"]\n')
    (source/'value.py').write_text('def value(x):\n    return 2\n')
    assert grader.grade(source)['passed'] is False


def test_target_excluded_by_default_marker_filter_is_ineligible(tmp_path):
    source=tmp_path/'source';fixture_repo(source)
    (source/'pyproject.toml').write_text('[tool.pytest.ini_options]\naddopts = "-m \'not stress\'"\nmarkers = ["stress: opt-in stress tests"]\n')
    (source/'test_value.py').write_text('import pytest\n@pytest.mark.stress\ndef test_target():\n    assert False\n')
    with pytest.raises(ValueError,match='does not fail cleanly'):
        Grader(source,['test_value.py::test_target'],python=sys.executable)


def test_grader_refuses_test_tampering(tmp_path):
    source = tmp_path / "source"
    fixture_repo(source)
    grader = Grader(source, ["test_value.py::test_target"], python=sys.executable)
    (source / "test_value.py").write_text("def test_target(): pass\n")
    assert not grader.grade(source)["passed"]


def test_grader_refuses_pytest_shadow(tmp_path):
    source=tmp_path/"source"
    fixture_repo(source)
    grader=Grader(source,["test_value.py::test_target"],python=sys.executable)
    (source/"pytest.py").write_text("raise SystemExit(0)\n")
    assert grader.grade(source)["reason"] == "protected tests changed"


def test_grader_rejects_source_attempt_to_forge_report(tmp_path):
    source=tmp_path/"source";fixture_repo(source)
    grader=Grader(source,["test_value.py::test_target"],python=sys.executable)
    (source/"value.py").write_text("import sys,os\nfrom pathlib import Path\nreport=next(a.split('=',1)[1] for a in sys.argv if a.startswith('--junitxml='))\nPath(report).write_text('<testsuite errors=\"0\"><testcase classname=\"test_value\" name=\"test_target\"/><testcase classname=\"test_value\" name=\"test_existing\"/></testsuite>')\nos._exit(0)\n")
    assert grader.grade(source)["passed"] is False


def test_grader_requires_failed_parameter_to_pass_not_skip(tmp_path):
    source=tmp_path/"source";fixture_repo(source)
    grader=Grader(source,["test_value.py"],python=sys.executable)
    (source/"value.py").write_text("def value(x):\n    if x == 1:\n        import pytest\n        pytest.skip('not fixed')\n    return 1\n")
    assert grader.grade(source)["passed"] is False


def test_missing_or_already_green_target_invalid(tmp_path):
    source = tmp_path / "source"
    fixture_repo(source)
    with pytest.raises(ValueError):
        Grader(source, ["test_value.py::test_missing"], python=sys.executable)
    with pytest.raises(ValueError):
        Grader(source, ["test_value.py::test_existing"], python=sys.executable)


def test_manifest_full_split_counts():
    rows=[]
    for kind, heldout in [("A",3),("B",2),("Mixed",3)]:
        for i in range(8):
            rows.append({"id":f"{kind.lower()}-{i}","kind":kind,"split":"heldout" if i < heldout else "dev",
                "repo":"pallets/click","commit":f"{len(rows)+1:040x}","issue_url":f"https://github.com/pallets/click/issues/{len(rows)+1}",
                "issue":"Original report", "targets":["tests/test_bug.py::test_bug"],"source_paths":["src/click/core.py"]})
    assert validate_manifest(rows) == rows
    rows[0]["split"]="dev"
    with pytest.raises(ValueError):
        validate_manifest(rows)


def test_schedule_rejects_fake_or_unequal_budget():
    rows=[{"contestant":x,"model":"same","token_cap":100,"timeout":60,"tools":["read_file"],"fake":False} for x in ["Parent A","Parent B","Child","Control","Baseline"]]
    validate_schedule(rows)
    rows[2]["fake"]=True
    with pytest.raises(ValueError):
        validate_schedule(rows)


def test_aggregate_is_seed_mean_and_range():
    rows=[{"contestant":"Child","kind":"A","seed":seed,"passed":passed,"split":"heldout","fake":False} for seed, passed in [(0,True),(0,True),(1,False),(1,False),(2,True),(2,False)]]
    result=aggregate(rows)
    assert result["Child"]["A"] == {"mean":.5,"min":0,"max":1,"runs":3}


def test_runner_requires_validated_task_set_before_results(tmp_path):
    from brood.ledger import Ledger
    rows=[{"contestant":x,"model":"same","token_cap":100,"timeout":60,"tools":["read_file"],"fake":False} for x in ["Parent A","Parent B","Child","Control","Baseline"]]
    with pytest.raises(ValueError):
        run([],rows,lambda *_:None,Ledger(tmp_path/"events"),tmp_path/"results.csv",restore=lambda _:True,
            frozen={"preregistered":True,"genomes_frozen":True,"preparation_budget_equal":True})
    assert not (tmp_path/"results.csv").exists()


def test_grader_subprocesses_import_candidate_src_tree(tmp_path):
    source=tmp_path/"source";fixture_repo(source)
    (source/"src").mkdir();(source/"value.py").replace(source/"src/value.py")
    with (source/"test_value.py").open("a") as stream:
        stream.write("\ndef test_subprocess():\n    import subprocess,sys\n    result=subprocess.run([sys.executable,'-c','from value import value; assert value(0)==1'],capture_output=True)\n    assert result.returncode==0\n")
    grader=Grader(source,["test_value.py::test_target"],python=sys.executable)
    (source/"src/value.py").write_text("def value(x):\n    return 1\n")
    assert grader.grade(source)["passed"]


def test_runner_uses_agent_elapsed_time_and_keeps_usage_when_grading_fails(tmp_path):
    import time
    from brood.ledger import Ledger
    tasks=[{"id":"unit-"+str(i),"kind":kind,"split":"dev","repo":"unit/fixture","commit":str(i)*40,
            "issue_url":"https://github.com/unit/fixture/issues/"+str(i),"issue":"unit fixture","targets":["test_x.py"],"source_paths":["x.py"],"source":str(tmp_path)}
           for i,kind in enumerate(("A","B","Mixed"),1)]
    contestants=[{"contestant":name,"model":"unit","token_cap":100,"timeout":.01,"tools":[],"fake":False}
                 for name in ("Parent A","Parent B","Child","Control","Baseline")]
    class Judge:
        calls=0
        def __init__(self,*args,**kwargs):pass
        def grade(self,*args):
            Judge.calls+=1
            if Judge.calls==1:raise ValueError("unit grading error")
            return {"passed":True,"diff_bytes":1}
    def execute(*args):
        time.sleep(.015)
        return {"fake":False,"tokens":2,"cost_usd":.001,"seconds":.001,"candidate":str(tmp_path)}
    destination=tmp_path/"results.csv"
    run(tasks,contestants,execute,Ledger(tmp_path/"events"),destination,restore=lambda _:True,
        frozen={"preregistered":True,"genomes_frozen":True,"preparation_budget_equal":True},pilot=True,grader_factory=Judge)
    rows=list(csv.DictReader(destination.open()))
    assert len(rows)==45 and all(r["passed"]=="True" and float(r["seconds"])==.001 for r in rows[1:])
    assert [row["task_id"] for row in rows]==[task["id"] for task in tasks for _ in range(15)]
    assert rows[0]["tokens"]=="2" and float(rows[0]["cost_usd"])==.001 and rows[0]["error"]=="ValueError"


def test_infrastructure_errors_cannot_establish_a_win():
    from bench.run_bench import evaluate_win,CONTESTANTS
    tasks=[]
    for kind,count in (("A",3),("B",2),("Mixed",3)):
        for i in range(8):
            index=len(tasks)+1
            tasks.append({"id":f"unit-{index}","kind":kind,"split":"heldout" if i<count else "dev",
                "repo":"unit/fixture","commit":f"{index:040x}","issue_url":f"https://github.com/unit/fixture/issues/{index}",
                "issue":"unit fixture","targets":["test_x.py"],"source_paths":["x.py"]})
    rows=[{"task_id":t["id"],"contestant":name,"seed":seed,"kind":t["kind"],"split":t["split"],"fake":False,
           "passed":name=="Child","error":""} for t in tasks for name in CONTESTANTS for seed in range(3)]
    assert evaluate_win(rows,tasks)["established"]
    rows[0]["error"]="AdapterError"
    assert not evaluate_win(rows,tasks)["established"]
