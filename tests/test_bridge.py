import json
import threading
import time
from pathlib import Path
import pytest
from brood.bridge import QueuedWorkspace
from brood.limits import Refused


def test_queue_exchanges_only_tool_request_and_correlated_result(tmp_path):
    workspace=QueuedWorkspace(tmp_path)
    output=[]
    thread=threading.Thread(target=lambda:output.append(workspace.call("read_file",{"path":"value.py"},2)))
    thread.start()
    deadline=time.monotonic()+2
    while not (tmp_path/"request.json").exists() and time.monotonic()<deadline:
        time.sleep(.01)
    request=json.loads((tmp_path/"request.json").read_text())
    assert request["tool"]=="read_file" and request["args"]=={"path":"value.py"}
    (tmp_path/"response.json").write_text(json.dumps({"id":request["id"],"result":"x = 1"}))
    thread.join(2)
    assert output==["x = 1"]


def test_queue_timeout_kill_and_unknown_tool_refuse(tmp_path):
    workspace=QueuedWorkspace(tmp_path)
    with pytest.raises(Refused):
        workspace.call("unknown",{},.01)
    with pytest.raises(Refused):
        workspace.call("read_file",{"path":"value.py"},.02)
    (tmp_path/"KILL").write_text("stop")
    with pytest.raises(Refused):
        workspace.run_tests(.01)


def test_queue_refuses_mismatched_response_and_secret_request(tmp_path):
    workspace = QueuedWorkspace(tmp_path)
    (tmp_path / "response.json").write_text(json.dumps({"id":"wrong","result":"forged"}))
    with pytest.raises(Refused):
        workspace.call("read_file", {"path":"value.py"}, .02)
    with pytest.raises(Refused):
        workspace.call("write_file", {"path":"x", "content":"sk-" + "x" * 30}, .02)


def test_ordinary_tool_error_is_returned_for_agent_to_correct(tmp_path):
    workspace = QueuedWorkspace(tmp_path)
    output=[]
    thread=threading.Thread(target=lambda:output.append(workspace.call("read_file",{"path":"missing"},2)))
    thread.start()
    deadline=time.monotonic()+2
    while not (tmp_path/"request.json").exists() and time.monotonic()<deadline:
        time.sleep(.01)
    request=json.loads((tmp_path/"request.json").read_text())
    (tmp_path/"response.json").write_text(json.dumps({"id":request["id"],"result":{"error":"FileNotFoundError"}}))
    thread.join(2)
    assert output==[{"error":"FileNotFoundError"}]
