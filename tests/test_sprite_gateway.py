import json
import pytest
from brood.sprites_adapter import SpriteGateway


def test_provider_request_runs_inside_sprite_without_host_credentials():
    class CLI:
        def exec(self,name,argv,*,stdin=None,timeout=120):
            assert name=="brood-parent-a"
            payload=json.loads(stdin)
            assert payload["path"]=="/user"
            assert "Authorization" not in stdin
            return '{"login":"brood-owner"}'
    gateway=SpriteGateway(CLI(),"brood-parent-a","https://api.sprites.dev/v1/gateway/github/test")
    assert gateway.request("GET","/user")=={"login":"brood-owner"}
    with pytest.raises(ValueError):
        gateway.request("GET","https://evil.test/")


def test_relay_preserves_safe_provider_status_errors():
    from brood.sprites_adapter import AdapterError
    class CLI:
        def exec(self,*args,**kwargs):return '{"_brood_transport_error":"upstream HTTP 404"}'
    with pytest.raises(AdapterError,match="HTTP 404"):
        SpriteGateway(CLI(),"brood-parent-a","https://api.sprites.dev/v1/gateway/github/unit").request("GET","/repos/unit/missing")


def test_relay_refuses_credential_payload_before_sending_it():
    class CLI:
        def exec(self,*args,**kwargs):raise AssertionError("credential reached Sprite")
    with pytest.raises(ValueError):
        SpriteGateway(CLI(),"brood-parent-a","https://api.sprites.dev/v1/gateway/github/unit").request("POST","/test",{"body":"sk-or-v1-"+"a"*40})


def test_provider_metadata_tokens_are_removed_without_losing_usage():
    from brood.sprites_adapter import sanitize_provider_result
    assert sanitize_provider_result({"temp_clone_token":"private","usage":{"total_tokens":42}})=={
        "temp_clone_token":"[redacted]","usage":{"total_tokens":42}}
