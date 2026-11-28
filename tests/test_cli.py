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
