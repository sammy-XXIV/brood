from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


class ExecutionUnavailable(RuntimeError):
    pass


class Bubblewrap:
    """Networkless Linux tool process; app/controller files and Sprite sockets are absent."""
    def __init__(self, binary="bwrap", dependencies="/opt/brood-deps", *, sudo=False):
        self.binary,self.dependencies=binary,dependencies
        self.sudo=sudo
        self.verified=False

    def command(self,workspace: Path,argv: list[str]) -> list[str]:
        root=Path(workspace).resolve()
        args=(["sudo","-n"] if self.sudo else [])+[self.binary,"--unshare-all","--die-with-parent","--new-session","--cap-drop","ALL","--clearenv"]
        for name in ("/usr","/bin","/lib","/lib64"):
            if Path(name).exists():
                args += ["--ro-bind",name,name]
        if Path(self.dependencies).is_dir():
            args += ["--ro-bind",self.dependencies,self.dependencies]
        args += ["--dir","/proc","--dev","/dev","--tmpfs","/tmp","--dir","/home",
                 "--bind",str(root),"/workspace","--chdir","/workspace",
                 "--setenv","PATH","/usr/local/bin:/usr/bin:/bin","--setenv","HOME","/tmp",
                 "--setenv","PYTHONPATH",self.dependencies+":/workspace/src:/workspace",
                 "--setenv","PYTEST_DISABLE_PLUGIN_AUTOLOAD","1","--setenv","PYTHONDONTWRITEBYTECODE","1",
                 "--",*argv]
        return args

    def verify(self):
        if os.name!="posix" or not shutil.which(self.binary):
            raise ExecutionUnavailable("Linux bubblewrap required; refusing live execution")
        with tempfile.TemporaryDirectory(prefix="brood-sandbox-") as directory:
            probe="""import pathlib,socket
assert not pathlib.Path('/.sprite').exists()
assert not pathlib.Path('/home/sprite').exists()
assert not pathlib.Path('/proc/1/root/home/sprite').exists()
s=socket.socket();s.settimeout(.5)
assert s.connect_ex(('1.1.1.1',443)) != 0
print('BROOD_ISOLATION_OK')
"""
            try:
                result=subprocess.run(self.command(Path(directory),["python3","-c",probe]),stdin=subprocess.DEVNULL,
                                      capture_output=True,text=True,timeout=10,env={"PATH":os.environ.get("PATH","")})
            except (OSError,subprocess.TimeoutExpired):
                raise ExecutionUnavailable("sandbox probe failed") from None
            if result.returncode or result.stdout.strip()!="BROOD_ISOLATION_OK":
                raise ExecutionUnavailable("network/filesystem isolation unverified")
        self.verified=True
        return self
