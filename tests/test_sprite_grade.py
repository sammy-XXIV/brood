import json
from pathlib import Path
from brood.ledger import Ledger
from brood.limits import Limits
from bench.sprite_grade import SpriteGrader


def test_unchanged_artifact_is_rejected_without_executing_it(tmp_path):
    source=tmp_path/'source';source.mkdir();(source/'value.py').write_text('x=0')
    class CLI:
        def __getattr__(self,name):raise AssertionError('unchanged artifacts need no remote execution')
    ledger=Ledger(tmp_path/'events');limits=Limits(tmp_path/'limits',ledger)
    grader=SpriteGrader(source,['test_value.py'],cli=CLI(),worker='brood-judge',checkpoint='v1',limits=limits,ledger=ledger,python='/runtime/python')
    result=grader.grade(source)
    assert result['passed'] is False and result['diff_bytes']==0
    assert result['tests_run'] is False and result['previously_passing_tests'] is None


def test_grading_runs_on_isolated_sprite_and_always_resets_it(tmp_path):
    source=tmp_path/"source";source.mkdir();(source/"value.py").write_text("x=0")
    candidate=tmp_path/"candidate";candidate.mkdir();(candidate/"value.py").write_text("x=1")
    class CLI:
        def __init__(self): self.calls=[]
        def restore(self,*args): self.calls.append("restore")
        def prune_checkpoints(self,*args): self.calls.append("prune")
        def deny_network(self,*args): self.calls.append("deny")
        def install_bytes(self,name,files):
            self.calls.append("upload")
            assert any(p.endswith("/source/value.py") and v==b"x=0" for p,v in files.items())
            assert any(p.endswith("/candidate/value.py") and v==b"x=1" for p,v in files.items())
        def install_files(self,name,files):
            if 'bench/grade.py' in files:
                assert 'suite_mark_expression' in files['bench/grade.py']
        def exec(self,*args,**kwargs):
            self.calls.append("remote_grade")
            return json.dumps({"passed":True,"diff_bytes":3,"reason":"pass","previously_passing_tests":2})
    cli=CLI();ledger=Ledger(tmp_path/"events");limits=Limits(tmp_path/"limits",ledger)
    grader=SpriteGrader(source,["test_value.py"],cli=cli,worker="brood-judge",checkpoint="v1",limits=limits,ledger=ledger,python="/runtime/python")
    assert grader.grade(candidate)["passed"]
    assert cli.calls==["restore","prune","deny","upload","remote_grade","restore","prune"]
