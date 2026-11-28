from pathlib import Path
import pytest
from brood.ledger import Ledger
from brood.limits import Limits,Refused


def test_only_killed_family_can_replace_reserved_infrastructure_without_more_capacity(tmp_path):
    limits=Limits(tmp_path/"control",Ledger(tmp_path/"events"),population_cap=1)
    limits.register("brood-execution")
    with pytest.raises(Refused):limits.replace_stopped_resource("brood-execution","brood-execution-2")
    limits.kill()
    limits.replace_stopped_resource("brood-execution","brood-execution-2")
    with limits._transaction() as connection:
        assert dict(connection.execute("SELECT id,state FROM agents"))=={"brood-execution":"retired","brood-execution-2":"active"}
    with pytest.raises(Refused):limits.check()
    with pytest.raises(Refused):limits.replace_stopped_resource("brood-execution-2","brood-child-one")


def test_operator_recovery_requires_live_verification_and_preserves_spend(tmp_path):
    limits=Limits(tmp_path/"control",Ledger(tmp_path/"events"))
    limits.register("brood-judge")
    reservation=limits.reserve_spend(.1)
    limits.kill()
    with pytest.raises(Refused):limits.resume_after_repair(["brood-judge"],lambda:False)
    with pytest.raises(Refused):limits.check()
    limits.resume_after_repair(["brood-judge"],lambda:True)
    limits.check()
    assert limits.accounted_spend()==.1
    limits.settle_spend(reservation,.01)
    assert limits.accounted_spend()==.01
