import pytest
from brood.github_adapter import GitHub
from brood.sprites_adapter import AdapterError


def test_project_fork_is_created_only_for_a_missing_owned_name():
    class Gateway:
        def __init__(self):self.calls=[]
        def request(self,method,path,data=None):
            self.calls.append((method,path,data))
            if path=="/user":return {"login":"unit-owner"}
            if method=="GET":raise AdapterError("upstream HTTP 404")
            return {"full_name":"unit-owner/brood-fixture","fork":True,"parent":{"full_name":"unit/source"}}
    gateway=Gateway()
    assert GitHub(gateway).project_fork("unit/source","brood-fixture")["full_name"]=="unit-owner/brood-fixture"
    assert gateway.calls[-1]==("POST","/repos/unit/source/forks",{"name":"brood-fixture","default_branch_only":False})


def test_provider_failures_do_not_trigger_fork_creation():
    class Gateway:
        def request(self,method,path,data=None):
            if path=="/user":return {"login":"unit-owner"}
            assert method=="GET"
            raise AdapterError("upstream HTTP 503")
    with pytest.raises(AdapterError):GitHub(Gateway()).project_fork("unit/source","brood-fixture")
