import json
from pathlib import Path
from brood.live import LiveRunner
from brood.ledger import Ledger
from brood.limits import Limits


def test_task_checkpoint_is_reused_only_for_same_verified_source(tmp_path):
    source=tmp_path/"source";source.mkdir();(source/"value.py").write_text("x=0")
    class CLI:
        checkpoints=0
        available=True
        def api(self,*args):
            return [{"id":"v"+str(i)} for i in range(1,self.checkpoints+2)] if self.available else []
        def restore(self,*args):pass
        def prune_checkpoints(self,*args):pass
        def install_bytes(self,*args):pass
        def install_files(self,*args):pass
        def checkpoint(self,*args):
            self.checkpoints+=1
            return "v"+str(self.checkpoints+1)
    cli=CLI();ledger=Ledger(tmp_path/"events");limits=Limits(tmp_path/"limits",ledger)
    runner=LiveRunner(cli,tmp_path,{"worker":"brood-execution","id":"worker-id","checkpoint":"v1","python":"/runtime/python"},limits,ledger)
    task={"id":"dev-unit","source":str(source),"split":"dev"}
    first=runner.prepare_task(task)
    assert runner.prepare_task(task)==first and cli.checkpoints==1
    (source/"value.py").write_text("x=1")
    second=runner.prepare_task(task)
    assert second["checkpoint"]!=first["checkpoint"] and cli.checkpoints==2
    cli.available=False
    assert runner.prepare_task(task)["checkpoint"]!=second["checkpoint"]
