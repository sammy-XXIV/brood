from brood.sprites_adapter import CLI


def test_cli_output_uses_utf8_for_unicode_progress(monkeypatch):
    import subprocess
    from types import SimpleNamespace
    def run(*args,**kwargs):
        assert kwargs['encoding']=='utf-8'
        return SimpleNamespace(returncode=0,stdout='Checkpoint created ✓',stderr='')
    monkeypatch.setattr(subprocess,'run',run)
    assert CLI('unused').call(['checkpoint','create'])=='Checkpoint created ✓'

def test_multiline_python_exec_is_encoded(monkeypatch):
    cli=CLI("sprite")
    seen=[]
    monkeypatch.setattr(cli,"call",lambda args,**kwargs:seen.append(args) or "ok")
    assert cli.exec("brood-parent-a",["python3","-c","print('one')\nprint('two')"])=="ok"
    assert not any("\n" in part for part in seen[0])

def test_python_stdin_is_not_lost_in_legacy_cli(monkeypatch):
    cli=CLI("sprite");seen=[]
    monkeypatch.setattr(cli,"call",lambda args,**kwargs:seen.append((args,kwargs)) or "ok")
    cli.exec("brood-parent-a",["python3","-c","import json,sys; print(json.load(sys.stdin))"],stdin='{"x":1}')
    assert seen[0][1]["stdin"] is None
    assert "StringIO" in " ".join(seen[0][0])

def test_upload_uses_documented_filesystem_api(monkeypatch):
    cli=CLI("sprite");seen=[]
    monkeypatch.setattr(cli,"call",lambda args,**kwargs:seen.append(args) or "{}")
    cli.install_files("brood-parent-a",{"brood/test.py":"pass\n"})
    assert seen[0][0]=="api"
    assert "/fs/write?" in seen[0][1] and "workingDir=" in seen[0][1]
    assert "--data-binary" in seen[0]


def test_model_label_is_explicit_and_workers_are_unlabelled(monkeypatch):
    cli=CLI("sprite"); seen=[]
    monkeypatch.setattr(cli,"call",lambda args,**kwargs:seen.append(args) or "{}")
    cli.create("brood-worker")
    cli.create("brood-parent-b",labels=("brood-model",))
    assert "--label" not in seen[0]
    assert seen[2][2:4] == ["--label", "brood-model"]


def test_network_denial_requires_confirmed_policy(monkeypatch):
    import pytest
    from brood.sprites_adapter import AdapterError
    cli=CLI("sprite")
    monkeypatch.setattr(cli,"api",lambda *args: {"rules":[]})
    with pytest.raises(AdapterError):
        cli.deny_network("brood-worker")


def test_upload_refuses_linux_absolute_paths_on_windows():
    import pytest
    cli=CLI("unused")
    for path in ("/tmp/outside","\\tmp\\outside","C:/outside","../outside"):
        with pytest.raises(ValueError):
            cli.install_files("brood-worker",{path:"bad"})


def test_binary_upload_validates_paths_before_encoding(monkeypatch):
    import pytest
    cli=CLI("unused");seen=[]
    monkeypatch.setattr(cli,"install_files",lambda name,files:seen.append(files))
    monkeypatch.setattr(cli,"exec",lambda *args,**kwargs:"ok")
    cli.install_bytes("brood-worker",{"deps/example.whl":bytes(range(256))})
    assert len(seen)==1
    with pytest.raises(ValueError):
        cli.install_bytes("brood-worker",{"/tmp/outside":b"bad"})


def test_prune_removes_pre_restore_snapshots_and_checks_visible_mounts(monkeypatch):
    cli=CLI("unused");deleted=[]
    versions=[{"id":"Current"},{"id":"v1"},{"id":"v2"}]
    monkeypatch.setattr(cli,"api",lambda *args:list(versions))
    def call(args,**kwargs):
        deleted.append(args)
        versions[:]=[row for row in versions if row["id"]!=args[-1]]
        return ""
    monkeypatch.setattr(cli,"call",call)
    monkeypatch.setattr(cli,"exec",lambda *args,**kwargs:'{"visible":["v1"],"removed_still_accessible":[]}')
    cli.prune_checkpoints("brood-worker",{"v1"})
    assert deleted==[["checkpoint","delete","--sprite","brood-worker","v2"]]


def test_restore_wakes_worker_before_requesting_rollback(monkeypatch):
    cli=CLI("unused");steps=[]
    def execute(name,argv,**kwargs):
        if argv[0]=="curl":
            method=argv[argv.index("--request")+1]
            steps.append("hold:"+method)
            return "201" if method=="POST" else "204"
        steps.append("exec")
        return ""
    monkeypatch.setattr(cli,"exec",execute)
    monkeypatch.setattr(cli,"api",lambda *args,**kwargs:steps.append("restore") or [{"type":"complete","data":"v1"}])
    cli.restore("brood-worker","v1")
    assert steps==["hold:POST","restore","exec","hold:DELETE"]


def test_restore_revokes_registered_jobs_without_erasing_their_results(tmp_path):
    from brood.sprites_adapter import revoke_restored_jobs
    job=tmp_path/".runtime/bridge"/("a"*32);job.mkdir(parents=True)
    (job/"config.json").write_text('{"lease_id":"old"}')
    (job/"result.json").write_text('{"result":"failed"}')
    revoke_restored_jobs(tmp_path)
    assert not (job/"config.json").exists() and (job/"KILL").exists()
    assert (job/"result.json").read_text()=='{"result":"failed"}'
    revoke_restored_jobs(tmp_path)


def test_lifecycle_http_deadline_is_explicit_and_bounded(monkeypatch):
    cli=CLI("unused");seen=[]
    monkeypatch.setattr(cli,"call",lambda args,**kwargs:seen.append((args,kwargs)) or '{}')
    cli.api("POST","/v1/sprites/brood-worker/checkpoints/v1/restore",timeout=300)
    assert seen[0][1]["timeout"]==330
    assert seen[0][0][seen[0][0].index("--max-time")+1]=="300"


def test_checkpoint_keeps_worker_awake_and_uses_lifecycle_deadline(monkeypatch):
    cli=CLI('unused');seen=[]
    def execute(name,argv,**kwargs):
        method=argv[argv.index('--request')+1]
        seen.append(method)
        return '201' if method=='POST' else '204'
    def api(*args,**kwargs):
        assert kwargs['timeout']==300
        seen.append('checkpoint')
        return [{'type':'complete','data':'Checkpoint v5 created'}]
    monkeypatch.setattr(cli,'exec',execute)
    monkeypatch.setattr(cli,'api',api)
    assert cli.checkpoint('brood-worker')=='v5'
    assert seen==['POST','checkpoint','DELETE']


def test_checkpoint_copy_exports_a_restored_parent_without_requiring_mounts(monkeypatch):
    import base64,json
    cli=CLI('unused');seen=[]
    monkeypatch.setattr(cli,'restore',lambda *args:seen.append('restore'))
    def execute(name,argv,**kwargs):
        assert '/.sprite/checkpoints/' not in argv[2]
        seen.append('export')
        return base64.b64encode(json.dumps({'brood/server.py':'pass'}).encode()).decode()
    monkeypatch.setattr(cli,'exec',execute)
    monkeypatch.setattr(cli,'create',lambda *args,**kwargs:seen.append('create') or {'id':'owned-child'})
    monkeypatch.setattr(cli,'install_files',lambda *args:seen.append('install'))
    assert cli.create_from_checkpoint('brood-parent-a','v2','brood-child-one')['id']=='owned-child'
    assert seen==['restore','export','create','install']


def test_checkpoint_copy_accepts_an_explicit_operator_broker_provisioner(monkeypatch):
    import base64,json
    provisioned=[]
    cli=CLI('unused',broker_provisioner=lambda name:provisioned.append(name) or {'id':'owned'})
    monkeypatch.setattr(cli,'restore',lambda *args:None)
    monkeypatch.setattr(cli,'exec',lambda *args,**kwargs:base64.b64encode(json.dumps({'brood/agent.py':'pass'}).encode()).decode())
    monkeypatch.setattr(cli,'install_files',lambda *args:None)
    cli.create_from_checkpoint('brood-parent-a','v2','brood-child-one')
    assert provisioned==['brood-child-one']
