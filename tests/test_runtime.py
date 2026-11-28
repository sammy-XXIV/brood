import json
import sys
import threading
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import pytest
from brood.agent import Agent, Workspace
from brood.genome import load
from brood.ledger import Ledger
from brood.llm import LocalFake
from brood.server import make_server


def reply(value, tokens=10):
    return {"content": json.dumps(value), "tokens": tokens, "cost_usd": 0}


def test_agent_writes_then_checks_tests(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "check.py").write_text("from value import x\nassert x == 2\n")
    model = LocalFake([reply({"tool": "write_file", "args": {"path": "value.py", "content": "x = 2\n"}}), reply({"done": True, "lesson": "Check values"})])
    agent = Agent(load(Path("genomes/parent_a")), model, Workspace(work, [sys.executable, "check.py"]), Ledger(tmp_path / "events.jsonl"))
    result = agent.run("Correct x", token_cap=1000)
    assert result["tests_passed"] is True
    assert result["tokens"] == 20
    assert len(Ledger(tmp_path / "events.jsonl").read()) >= 3


@pytest.mark.parametrize("path", ["../outside", "/etc/passwd", ".git/config", "tests/test.py"])
def test_workspace_refuses_paths(tmp_path, path):
    workspace = Workspace(tmp_path, [sys.executable, "-c", "pass"])
    with pytest.raises(ValueError):
        workspace.write_file(path, "bad")


def test_agent_cannot_self_declare_green(tmp_path):
    model = LocalFake([reply({"done": True, "lesson": "Fixed"})])
    agent = Agent(load(Path("genomes/parent_a")), model, Workspace(tmp_path, [sys.executable, "-c", "raise SystemExit(1)"]), Ledger(tmp_path / "events"))
    assert agent.run("fix")["tests_passed"] is False


def test_final_verification_replaces_test_evidence_after_a_later_edit(tmp_path):
    (tmp_path/'value.py').write_text('x=0')
    actions=[reply({"tool":"run_tests","args":{}}),reply({"tool":"write_file","args":{"path":"value.py","content":"x=2"}})]
    workspace=Workspace(tmp_path,[sys.executable,"-c","from value import x; assert x==2"])
    genome=load(Path("genomes/parent_a"))
    first=Agent(genome,LocalFake(actions),workspace,Ledger(tmp_path/"events1")).run("fix",max_steps=1)
    assert first["tests_ran"] and first["test_exit_code"]==1
    second=Agent(genome,LocalFake(actions),workspace,Ledger(tmp_path/"events2")).run("fix",max_steps=2)
    assert second["tests_ran"] and second["test_exit_code"]==0 and second['tests_passed']


def test_killed_agent_does_not_run_final_verification(tmp_path):
    workspace=Workspace(tmp_path,[sys.executable,'-c','pass'],stop=lambda:True)
    workspace.run_tests=lambda *_:pytest.fail('killed agent must not start tests')
    agent=Agent(load(Path('genomes/parent_a')),LocalFake([]),workspace,Ledger(tmp_path/'events'))
    result=agent.run('fix')
    assert not result['tests_ran'] and result['result']=='refused'


def test_file_tool_can_read_bounded_ranges_in_large_repository_files(tmp_path):
    (tmp_path/"core.py").write_text("header\n"*20000+"needle\n")
    workspace=Workspace(tmp_path,[sys.executable,"-c","pass"])
    assert workspace.read_file("core.py",start_line=20001,max_lines=1)=="needle\n"
    with pytest.raises(ValueError):workspace.read_file("core.py",max_lines=201)


def test_token_overflow_is_refused(tmp_path):
    model = LocalFake([reply({"done": True}, tokens=1001)])
    agent = Agent(load(Path("genomes/parent_a")), model, Workspace(tmp_path, [sys.executable, "-c", "pass"]), Ledger(tmp_path / "events"))
    assert agent.run("fix", token_cap=1000)["result"] == "refused"


def test_ledger_redacts_secrets(tmp_path):
    ledger = Ledger(tmp_path / "events")
    ledger.log("test", detail="sk-or-v1-" + "a"*40, authorization="bearer private")
    raw = ledger.path.read_text()
    assert "a"*40 not in raw and "bearer private" not in raw


def test_api_visitors_only_exchange_summaries(tmp_path):
    server = make_server(load(Path("genomes/parent_a")), Ledger(tmp_path / "events"), host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        data = json.loads(urlopen(base + "/health").read())
        assert data["agent"]["id"] == "parent-a"
        for route in ["/task", "/kill", "/shell", "/read_file"]:
            with pytest.raises(HTTPError) as error:
                urlopen(Request(base+route, data=b'{}', headers={"Content-Type":"application/json"}))
            assert error.value.code in (403, 404)
        with pytest.raises(HTTPError):
            urlopen(Request(base+"/courtship", data=b'{"files":{}}'))
    finally:
        server.shutdown()
        server.server_close()
