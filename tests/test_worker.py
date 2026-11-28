import json
import sys
from pathlib import Path
import pytest
from brood.worker import Worker
from brood.genome import load
from brood.llm import LocalFake
from brood.limits import Refused
from brood.ledger import Ledger


def test_worker_only_runs_registered_task_in_clean_checkout(tmp_path):
    source=tmp_path/"sources/bug"; source.mkdir(parents=True)
    (source/"check.py").write_text("raise SystemExit(1)\n")
    worker=Worker(tmp_path,load(Path("genomes/parent_a")),LocalFake([{"content":'{"done":true}',"tokens":1,"cost_usd":0}]),
                  {"bug":{"source":"sources/bug","issue":"fix","test_command":[sys.executable,"check.py"]}},Ledger(tmp_path/"events"))
    result=worker.run("bug")
    assert result["tests_ran"] and result["test_exit_code"]==1
    assert result["candidate"] != str(source)
    assert (source/"check.py").read_text()=="raise SystemExit(1)\n"
    with pytest.raises(Refused):
        worker.run("unknown")
    worker.limits.kill()
    with pytest.raises(Refused):
        worker.run("bug")


def test_pending_child_cannot_serve_tasks(tmp_path):
    genome=load(Path("genomes/parent_a"))
    genome.meta.update(id="child-one",parents=["parent-a","parent-b"],generation=1)
    worker=Worker(tmp_path,genome,LocalFake([]),{},Ledger(tmp_path/"events"))
    with pytest.raises(Refused):
        worker.run("bug")
