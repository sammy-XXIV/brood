import json
from contextlib import nullcontext
from pathlib import Path

import pytest
from brood.genome import load
from brood.ledger import Ledger
from brood.limits import Refused
from brood.remote_run import QueuedJobs


def test_private_task_api_accepts_only_registered_owner_jobs(tmp_path,monkeypatch):
    import brood.remote_run as remote
    genome=load(Path("genomes/parent_a"))
    worker=QueuedJobs(tmp_path,genome,Ledger(tmp_path/"events"))
    identity="a"*32
    root=tmp_path/".runtime/bridge"/identity;root.mkdir(parents=True)
    config={"agent_id":"parent-a","queue":str(root.resolve()),"timeout":10,"lease_id":"b"*32}
    (root/"config.json").write_text(json.dumps(config))
    monkeypatch.setattr(remote,"task_hold",lambda *args:nullcontext())
    monkeypatch.setattr(remote,"run_job",lambda r,c,**kwargs:{"result":"failed","queue":str(r)})
    assert worker.run(identity)["result"]=="failed"
    for value in ("unknown","../escape","c"*32):
        with pytest.raises(Refused): worker.run(value)


def test_job_cannot_redirect_its_queue_or_agent_identity(tmp_path):
    worker=QueuedJobs(tmp_path,load(Path("genomes/parent_a")),Ledger(tmp_path/"events"))
    identity="a"*32;root=tmp_path/".runtime/bridge"/identity;root.mkdir(parents=True)
    for config in ({"agent_id":"parent-b","queue":str(root.resolve())},{"agent_id":"parent-a","queue":"/outside"}):
        (root/"config.json").write_text(json.dumps(config))
        with pytest.raises(Refused): worker.run(identity)


def test_watcher_reads_only_its_configured_repo_and_ignores_pull_requests(tmp_path,monkeypatch):
    import brood.remote_run as remote
    calls=[]
    class GitHub:
        def __init__(self,*args):pass
        def issues(self,repo):
            calls.append(repo)
            return [{"number":1,"title":"A bug","html_url":"https://github.com/unit/fixture/issues/1"},
                    {"number":2,"title":"A PR","html_url":"unused","pull_request":{}}]
    monkeypatch.setattr(remote,"GitHub",GitHub)
    worker=QueuedJobs(tmp_path,load(Path("genomes/parent_a")),Ledger(tmp_path/"events"),
        watch_config={"repo":"unit/fixture","gateway":"https://api.sprites.dev/v1/gateway/github/unit"})
    assert worker.watch()["issues"]==[{"number":1,"title":"A bug","url":"https://github.com/unit/fixture/issues/1"}]
    assert calls==["unit/fixture"]
