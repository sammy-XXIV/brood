from brood.sprites_adapter import CLI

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
