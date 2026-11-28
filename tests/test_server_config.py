import json
import sys
from pathlib import Path
import pytest
from brood.genome import load,save
from brood import server


@pytest.mark.parametrize("summary",[False,True])
def test_service_default_loads_owner_runtime_but_summary_mode_is_explicit(tmp_path,monkeypatch,summary):
    genome=load(Path("genomes/parent_a"));save(genome,tmp_path/"genome")
    (tmp_path/"runtime_config.json").write_text(json.dumps({"mode":"queue","private_url_verified":True,"genome":"genome"}))
    captured=[]
    class Server:
        def serve_forever(self): pass
    monkeypatch.setattr(server,"make_server",lambda *args,**kwargs:captured.append(kwargs) or Server())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys,"argv",["brood.server","--genome","genome"]+(["--summary"] if summary else []))
    server.main()
    assert captured[0].get("controller_mode",False) is (not summary)
