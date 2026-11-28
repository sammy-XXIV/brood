import json
from pathlib import Path
import pytest
from bench.prepare import control,baseline,freeze
from brood.genome import load
from brood.ledger import Ledger
from brood.limits import Limits,Refused
from brood.llm import LocalFake


def test_control_is_one_call_and_never_reads_heldout(tmp_path):
    ledger=Ledger(tmp_path/"events"); limits=Limits(tmp_path/"limits",ledger)
    parent=load(Path("genomes/parent_a"))
    model=LocalFake([{"content":"Inspect Python logic and configuration, then verify tests.","tokens":50,"cost_usd":0}])
    genome=control(model,[{"split":"dev","id":"one","issue":"Fix config","kind":"B"}],parent.tools,1000,limits,ledger)
    assert len(model.calls)==1 and genome.memory==""
    assert genome.tools==parent.tools
    with pytest.raises(ValueError):
        control(model,[{"split":"heldout","issue":"secret"}],parent.tools,1000,limits,ledger)
    assert len(model.calls)==1


def test_baseline_has_equal_tools_and_no_specialization():
    parent=load(Path("genomes/parent_a"))
    genome=baseline(parent.tools)
    assert genome.tools==parent.tools and genome.memory==""


def test_control_can_use_exact_parental_experience_given_to_crossover(tmp_path):
    ledger=Ledger(tmp_path/'events');limits=Limits(tmp_path/'limits',ledger)
    parents=[load(Path('genomes/parent_a')),load(Path('genomes/parent_b'))]
    model=LocalFake([{'content':'Inspect logic and configuration, then verify tests.','tokens':60,'cost_usd':0}])
    control(model,[{'split':'dev','id':'one','issue':'dev report','kind':'A'}],parents[0].tools,8000,limits,ledger,parents=parents)
    payload=json.loads(model.calls[0][1]['content'])
    assert payload=={'parents':[{'prompt':p.prompt,'tools':p.tools,'memory':p.memory} for p in parents]}
    assert len(model.calls)==1


def test_freeze_requires_birth_approval(tmp_path):
    parent=load(Path("genomes/parent_a"))
    with pytest.raises(ValueError):
        freeze({"Child":parent},[],"model",12000,120,tmp_path/"frozen.json")
