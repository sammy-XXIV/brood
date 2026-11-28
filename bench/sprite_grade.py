from __future__ import annotations

import json
import uuid
from pathlib import Path

from brood.limits import Refused
from brood.sprites_adapter import AdapterError
from .grade import snapshot


class SpriteGrader:
    """Controller snapshot in; pytest executes only on the denied-network judge."""

    def __init__(self, source: Path, targets: list[str], *, cli, worker: str, checkpoint: str,
                 limits, ledger, python: str, timeout=120):
        self.files, self.targets = snapshot(Path(source)), targets
        self.cli, self.worker, self.checkpoint = cli, worker, checkpoint
        self.limits, self.ledger, self.python, self.timeout = limits, ledger, python, timeout

    def grade(self, candidate: Path) -> dict:
        self.limits.check()
        candidate_files=snapshot(Path(candidate))
        with self.limits.resource_lease(self.worker):
            self.cli.restore(self.worker,self.checkpoint)
            self.cli.prune_checkpoints(self.worker,{self.checkpoint})
            self.cli.deny_network(self.worker)
            try:
                relative=".runtime/grading/"+uuid.uuid4().hex
                files={relative+"/source/"+p:v for p,v in self.files.items()}
                files.update({relative+"/candidate/"+p:v for p,v in candidate_files.items()})
                self.cli.install_bytes(self.worker,files)
                config={"root":relative,"targets":self.targets,"python":self.python,"timeout":self.timeout}
                self.cli.install_files(self.worker,{relative+"/config.json":json.dumps(config)})
                script="""import os,json,pathlib
os.chdir('/home/sprite/brood')
from bench.grade import Grader
from brood.sprites_adapter import task_hold
p=json.loads(pathlib.Path('CONFIG').read_text())
root=pathlib.Path(p['root'])
with task_hold('brood-grade-'+root.name,min(3600,p['timeout']*4+60)):
 grader=Grader(root/'source',p['targets'],python=p['python'],timeout=p['timeout'])
 result=grader.grade(root/'candidate')
 result['previously_passing_tests']=len(grader.baseline.passing_tests)
print(json.dumps(result))
""".replace("CONFIG",relative+"/config.json")
                result=json.loads(self.cli.exec(self.worker,["python3","-c",script],timeout=self.timeout*4+60))
                self.limits.check()
                if type(result.get("passed")) is not bool or type(result.get("diff_bytes")) is not int:
                    raise Refused("invalid judge result")
                self.ledger.log("independent_grade",worker=self.worker,**result)
                return result
            finally:
                try:
                    self.cli.restore(self.worker,self.checkpoint)
                    self.cli.prune_checkpoints(self.worker,{self.checkpoint})
                except Exception as error:
                    self.ledger.log("judge_cleanup_failed",worker=self.worker,reason=str(error) if isinstance(error,AdapterError) else type(error).__name__)
                    self.limits.kill()
                    raise Refused("judge cleanup failed; family killed") from None
