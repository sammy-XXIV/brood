import pytest
from brood.sprites_adapter import CLI, AdapterError
from brood.secrets import scan


def test_upload_only_tracked_allowed_files(tmp_path):
    from scripts.deploy import bundle
    (tmp_path / "brood").mkdir()
    (tmp_path / "brood" / "agent.py").write_text("pass\n")
    (tmp_path / ".env").write_text("MUST_NOT_UPLOAD=yes")
    (tmp_path / ".sprites").mkdir()
    (tmp_path / ".sprites" / "sprites.json").write_text("private")
    payload = bundle(tmp_path, ["brood/agent.py", ".env", ".sprites/sprites.json"])
    assert list(payload) == ["brood/agent.py"]


def test_scan_reports_paths_never_values(tmp_path):
    key = "sk-or-v1-" + "a"*40
    (tmp_path / "bad").write_text(key)
    found = scan(tmp_path, environment={"SOMETHING": key})
    assert set(found) == {"file:bad", "env:SOMETHING"}
    assert key not in str(found)


def test_cli_control_plane_refused_in_sprite(monkeypatch):
    monkeypatch.setenv("SPRITE", "1")
    with pytest.raises(AdapterError):
        CLI("sprite")
