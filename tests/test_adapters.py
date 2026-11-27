import json
from pathlib import Path

import pytest

from brood.sprites_adapter import LocalFake, Gateway, SpritesAPI, AdapterError
from brood.llm import LocalFake as FakeLLM
from brood.github_adapter import LocalFake as FakeGitHub


def test_checkpoint_restores_and_spawn_is_clean(tmp_path):
    sprites = LocalFake(tmp_path)
    parent = sprites.create("parent")
    (parent / "state").write_text("before")
    checkpoint = sprites.checkpoint("parent")
    (parent / "state").write_text("after")
    sprites.restore("parent", checkpoint)
    assert (parent / "state").read_text() == "before"
    assert not list(sprites.create("child").iterdir())


@pytest.mark.parametrize("name", ["../escape", "/root", "bad/name", ""])
def test_sprite_names_cannot_escape(tmp_path, name):
    with pytest.raises(ValueError):
        LocalFake(tmp_path).create(name)


def test_fake_model_and_pr_are_explicit():
    reply = FakeLLM([{"content": "done", "tokens": 12, "cost_usd": 0}]).complete([], 100)
    assert reply["tokens"] == 12
    assert FakeGitHub().open_pr("a/b", "fix", "body", "branch")["html_url"].startswith("https://example.invalid/")


def test_gateway_rejects_arbitrary_origins_and_credentials():
    for url in ["http://api.sprites.dev/v1/gateway/github/x", "https://evil.test/", "https://user:pass@api.sprites.dev/v1/gateway/github/x"]:
        with pytest.raises(ValueError):
            Gateway(url)


def test_gateway_transport_has_no_auth_header():
    seen = []
    def transport(method, url, data, headers):
        seen.append((method, url, headers))
        return {"ok": True}
    gateway = Gateway("https://api.sprites.dev/v1/gateway/github/conn_test", transport)
    assert gateway.request("GET", "/user") == {"ok": True}
    assert not any(k.lower() == "authorization" for k in seen[0][2])
    with pytest.raises(ValueError):
        gateway.request("GET", "https://evil.test/")


def test_control_plane_is_not_constructible_inside_sprite(monkeypatch):
    monkeypatch.setenv("SPRITE", "yes")
    with pytest.raises(AdapterError):
        SpritesAPI(lambda: "never-read")
