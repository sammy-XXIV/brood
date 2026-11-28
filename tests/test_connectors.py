import pytest
from brood.sprites_adapter import connector_url,AdapterError


def test_discovery_uses_exact_returned_url():
    data={"connected":[{"provider":"openrouter","gateway_base_url":"https://api.sprites.dev/v1/gateway/openrouter/conn_one"}]}
    assert connector_url(data,"openrouter")==data["connected"][0]["gateway_base_url"]
    with pytest.raises(AdapterError):
        connector_url(data,"github")


def test_ambiguous_discovery_is_not_guessed():
    with pytest.raises(AdapterError):
        connector_url([{"provider":"github","gateway_base_url":"https://api.sprites.dev/v1/gateway/github/one"},
                       {"provider":"github","gateway_base_url":"https://api.sprites.dev/v1/gateway/github/two"}],"github")
