import sys
from pathlib import Path
import pytest
from brood.execution import Bubblewrap, ExecutionUnavailable
from brood.worker import Worker
from brood.genome import load
from brood.llm import LocalFake
from brood.ledger import Ledger
from brood.limits import Refused


def test_live_worker_requires_verified_os_boundary(tmp_path):
    model=LocalFake([]); model.is_fake=False
    worker=Worker(tmp_path,load(Path("genomes/parent_a")),model,{},Ledger(tmp_path/"events"))
    with pytest.raises(Refused,match="execution sandbox"):
        worker.run("any")


def test_sandbox_has_no_network_home_or_sprite_socket_mounts(tmp_path):
    sandbox=Bubblewrap()
    command=sandbox.command(tmp_path,["python3","-c","pass"])
    assert "--unshare-all" in command and "--clearenv" in command and "--die-with-parent" in command
    assert "/.sprite" not in command and "/home/sprite" not in command
    assert "--share-net" not in command
    assert command[command.index("--bind")+1] == str(tmp_path.resolve())


def test_unverified_sandbox_cannot_enable_live_worker(tmp_path):
    model=LocalFake([]); model.is_fake=False
    worker=Worker(tmp_path,load(Path("genomes/parent_a")),model,{},Ledger(tmp_path/"events"),execution=Bubblewrap())
    with pytest.raises(Refused):
        worker.run("any")


def test_generated_processes_have_no_proc_filesystem(tmp_path):
    command=Bubblewrap().command(tmp_path,["python3","-c","pass"])
    assert "--proc" not in command
    assert any(command[i:i+2]==["--dir","/proc"] for i in range(len(command)-1))
