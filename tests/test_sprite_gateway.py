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
