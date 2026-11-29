from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler


class AdapterError(RuntimeError):
    pass


@contextmanager
def task_hold(name: str, seconds: int):
    """Finite runtime hold through the documented local Tasks API; no credentials."""
    safe_name(name)
    if type(seconds) is not int or not 1 <= seconds <= 3600:
        raise ValueError("invalid task hold lifetime")
    command = ["curl", "--fail", "--silent", "--show-error", "--max-time", "10",
               "--unix-socket", "/.sprite/api.sock", "--header", "Content-Type: application/json"]
    try:
        subprocess.run([*command, "--request", "POST", "http://sprite/v1/tasks", "--data-binary",
                        json.dumps({"name": name, "expire": seconds})], check=True, capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        raise AdapterError("Sprite task hold unavailable") from None
    try:
        yield
    finally:
        try:
            subprocess.run([*command, "--request", "DELETE", "http://sprite/v1/tasks/" + name],
                           check=True, capture_output=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            raise AdapterError("Sprite task hold cleanup failed; finite expiry retained") from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise AdapterError("redirect refused")


def http(method: str, url: str, data=None, headers=None):
    payload = data if isinstance(data, bytes) else (json.dumps(data).encode() if data is not None else None)
    request = Request(url, payload, headers or {}, method=method)
    try:
        with build_opener(NoRedirect).open(request, timeout=90) as response:
            raw = response.read(4_194_305)
            if len(raw) > 4_194_304:
                raise AdapterError("response too large")
            if "ndjson" in response.headers.get("Content-Type", ""):
                return [json.loads(line) for line in raw.splitlines() if line]
            return json.loads(raw) if raw else {}
    except HTTPError as error:
        raise AdapterError(f"upstream HTTP {error.code}") from None
    except (URLError, TimeoutError, ValueError):
        raise AdapterError("upstream unavailable or invalid response") from None


def safe_name(name: str) -> str:
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", name):
        raise ValueError("invalid resource name")
    return name


def install_path(relative: str):
    if (not isinstance(relative,str) or not relative or relative.startswith(("/","\\"))
            or "\\" in relative or ":" in relative or ".." in relative.split("/")):
        raise ValueError("unsafe install path")


def revoke_restored_jobs(root: Path):
    for config in (Path(root)/".runtime/bridge").glob("*/config.json"):
        if config.is_symlink() or config.parent.is_symlink():
            raise ValueError("unsafe restored job registration")
        (config.parent/"KILL").write_text("checkpoint restore revoked this job\n")
        config.replace(config.parent/"config.revoked.json")


class Gateway:
    """Only accepts a gateway URL returned by Sprites connector discovery."""

    def __init__(self, base_url: str, transport: Callable = http):
        parsed = urlsplit(base_url)
        if (parsed.scheme != "https" or parsed.netloc != "api.sprites.dev"
                or not re.fullmatch(r"/v1/gateway/[a-z_]+/[A-Za-z0-9_-]+/?", parsed.path)
                or parsed.query or parsed.fragment):
            raise ValueError("invalid connector gateway")
        self.base_url = base_url.rstrip("/")
        self.transport = transport

    def request(self, method: str, path: str, data=None):
        if not path.startswith("/") or path.startswith("//") or ".." in path or "\\" in path or "://" in path:
            raise ValueError("invalid provider path")
        return self.transport(method, self.base_url + path, data, {"Content-Type": "application/json"})


def discover_connectors(transport: Callable = http):
    return transport("GET", "https://api.sprites.dev/v1/gateway/list", None, {})


def connector_url(discovery,provider: str) -> str:
    found=set()
    def visit(value):
        if isinstance(value,dict):
            if value.get("provider")==provider and isinstance(value.get("gateway_base_url"),str):
                found.add(Gateway(value["gateway_base_url"]).base_url)
            for child in value.values():
                visit(child)
        elif isinstance(value,list):
            for child in value:
                visit(child)
    visit(discovery)
    if len(found)!=1:
        raise AdapterError("connector absent or ambiguous; use the exact discovery URL")
    return found.pop()


class SpritesAPI:
    """Operator-side only. Never instantiate or upload its credential source in a Sprite."""

    def __init__(self, token_source: Callable[[], str], transport: Callable = http):
        if os.environ.get("SPRITE") or Path("/.sprite/api.sock").exists():
            raise AdapterError("control-plane client forbidden inside Sprite")
        self.token_source = token_source
        self.transport = transport
        self.is_fake = False

    def request(self, method: str, path: str, data=None):
        token = self.token_source()
        if not token or "\n" in token:
            raise AdapterError("operator authentication required")
        return self.transport(method, "https://api.sprites.dev/v1" + path, data,
                              {"Authorization": "Bearer " + token, "Content-Type": "application/json"})

    def create(self, name: str):
        return self.request("POST", "/sprites", {"name": safe_name(name), "url_settings": {"auth": "sprite"}})

    def get(self, name: str):
        return self.request("GET", f"/sprites/{safe_name(name)}")

    def checkpoint(self, name: str) -> str:
        events = self.request("POST", f"/sprites/{safe_name(name)}/checkpoint", {"comment": "BROOD before birth"})
        self._complete(events)
        for event in reversed(events):
            match = re.search(r"\b(v\d+)\b", str(event.get("data", "")))
            if event.get("type") == "complete" and match:
                return match.group(1)
        raise AdapterError("checkpoint id absent; refusing to infer it")

    def restore(self, name: str, checkpoint: str):
        if not re.fullmatch(r"v\d+", checkpoint):
            raise ValueError("invalid checkpoint id")
        self._complete(self.request("POST", f"/sprites/{safe_name(name)}/checkpoints/{checkpoint}/restore"))

    @staticmethod
    def _complete(events):
        if not isinstance(events, list) or not events or any(e.get("type") == "error" for e in events) or events[-1].get("type") != "complete":
            raise AdapterError("operation did not complete")

    def service(self, name: str, args: list[str]):
        return self.request("PUT", f"/sprites/{safe_name(name)}/services/brood", {
            "cmd": "python3", "args": args, "dir": "/home/sprite/brood", "needs": [], "http_port": 8080})

    def destroy(self, name: str):
        return self.request("DELETE", f"/sprites/{safe_name(name)}")


class LocalFake:
    is_fake = True

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.snapshots: dict[str, tuple[str, Path]] = {}

    def create(self, name: str) -> Path:
        path = self.root / safe_name(name)
        path.mkdir(exist_ok=False)
        return path

    def checkpoint(self, name: str) -> str:
        checkpoint = "v" + str(len(self.snapshots) + 1)
        target = self.root / ("snapshot-" + uuid.uuid4().hex)
        shutil.copytree(self.root / safe_name(name), target, symlinks=True)
        self.snapshots[checkpoint] = (name, target)
        return checkpoint

    def create_from_checkpoint(self, parent: str, checkpoint: str, child: str) -> Path:
        owner,source=self.snapshots[checkpoint]
        if owner != parent:
            raise AdapterError("checkpoint owner mismatch")
        destination=self.root/safe_name(child)
        shutil.copytree(source,destination,symlinks=True)
        return destination

    def prepare_child(self,genome,*,activate=False):
        from .genome import save
        save(genome,self.root/genome.meta["id"]/"genome")

    def restore(self, name: str, checkpoint: str):
        owner, source = self.snapshots[checkpoint]
        if owner != name:
            raise AdapterError("checkpoint belongs to different Sprite")
        self.destroy(name)
        shutil.copytree(source, self.root / safe_name(name), symlinks=True)

    def destroy(self, name: str):
        target = self.root / safe_name(name)
        if target.is_symlink() or target.resolve().parent != self.root:
            raise AdapterError("unsafe workspace")
        if target.exists():
            shutil.rmtree(target)


class CLI:
    """Host-side CLI transport. No token or inherited environment is sent to exec."""
    is_fake = False

    def __init__(self, executable="sprite", org=None, *, broker_provisioner=None):
        if os.environ.get("SPRITE") or Path("/.sprite/api.sock").exists():
            raise AdapterError("control-plane CLI forbidden inside Sprite")
        self.executable, self.org = executable, org
        self.broker_provisioner=broker_provisioner

    def call(self, args: list[str], *, stdin: str | None = None, timeout=120) -> str:
        argv = [self.executable] + (["-o", self.org] if self.org else []) + args
        try:
            result = subprocess.run(argv, input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            raise AdapterError("Sprites CLI unavailable or timeout") from None
        if result.returncode:
            status=re.search(r"returned error:\s*(\d{3})",result.stderr)
            reason="upstream HTTP "+status.group(1) if status else "exit "+str(result.returncode)
            if args[0]=="api":
                route=args[1].split("?")[0]
                reason+="; operation="+("restore" if route.endswith("/restore") else "checkpoints" if route.endswith("/checkpoints") else "api")
                try:
                    events=[json.loads(line) for line in result.stdout.splitlines() if line.strip()]
                    allowed={"complete","error","progress","info","stdout","stderr","started"}
                    types=[event.get("type") for event in events if isinstance(event,dict)]
                    reason+="; progress="+",".join(t if t in allowed else "other" for t in types[-8:])
                except (ValueError,TypeError):
                    pass
            for phrase in ("no exit frame received","handshake","connection reset","permission denied","no such file","timed out","Service Unavailable"):
                if phrase.lower() in (result.stderr+result.stdout).lower():
                    reason+="; "+phrase
            raise AdapterError("Sprites CLI failed ("+reason+")")
        return result.stdout

    def create(self, name: str, *, labels=()):
        flags = [item for label in labels for item in ("--label", safe_name(label))]
        self.call(["create", "--skip-console", *flags, safe_name(name)])
        return self.get(name)

    def deny_network(self, name: str):
        rules = {"rules": [{"domain": "*", "action": "deny"}]}
        self.api("POST", f"/v1/sprites/{safe_name(name)}/policy/network", rules)
        result = self.api("GET", f"/v1/sprites/{safe_name(name)}/policy/network")
        if result.get("rules") != rules["rules"]:
            raise AdapterError("execution network policy not verified")

    def read_json(self, name: str, relative: str):
        if not re.fullmatch(r"\.runtime/bridge/[a-f0-9]{32}/(?:request|response)\.json", relative):
            raise ValueError("invalid bridge path")
        path = f"/v1/sprites/{safe_name(name)}/fs/read?" + urlencode({"path": relative, "workingDir": "/home/sprite/brood"})
        raw = self.call(["api", path, "--", "--request", "GET", "--fail", "--silent", "--show-error"])
        if len(raw.encode()) > 100_000:
            raise AdapterError("bridge response oversized")
        return json.loads(raw)

    def bridge_request(self, name: str, relative: str):
        if not re.fullmatch(r"\.runtime/bridge/[a-f0-9]{32}/request\.json", relative):
            raise ValueError("invalid bridge request path")
        script = "import pathlib,json; p=pathlib.Path('/home/sprite/brood/" + relative + "'); print(p.read_text() if p.exists() and p.stat().st_size <= 100000 else 'null')"
        return json.loads(self.exec(name, ["python3", "-c", script], timeout=45))

    def bridge_reply(self, name: str, relative: str, content: str):
        from .genome import SECRET
        if not re.fullmatch(r"\.runtime/bridge/[a-f0-9]{32}/(?:response\.json|KILL)", relative) or SECRET.search(content):
            raise ValueError("invalid bridge reply")
        if len(content.encode()) > 16000:
            return self.install_files(name, {relative: content})
        script = "import pathlib,sys; p=pathlib.Path('/home/sprite/brood/" + relative + "'); q=p.with_suffix('.pending'); q.write_text(sys.stdin.read()); q.replace(p)"
        return self.exec(name, ["python3", "-c", script], stdin=content, timeout=45)

    def execute_tool(self, name: str, root: str, test_command: list[str], request: dict):
        if not re.fullmatch(r"\.runtime/candidates/[a-f0-9]{32}", root):
            raise ValueError("invalid task workspace")
        script = """import os,json,sys,pathlib
os.chdir('/home/sprite/brood')
from brood.agent import Workspace
from brood.ledger import redact
p=json.load(sys.stdin)
w=Workspace(pathlib.Path(p['root']),p['test_command'],allow_shell=True)
try:
 result={'id':p['request']['id'],'result':w.call(p['request']['tool'],p['request']['args'],p['request']['timeout'])}
except Exception as e:
 result={'id':p['request']['id'],'result':{'error':type(e).__name__}}
print(json.dumps(redact(result)))
"""
        payload = json.dumps({"root": root, "test_command": test_command, "request": request})
        if len(payload.encode()) <= 16000:
            return json.loads(self.exec(name, ["python3", "-c", script], stdin=payload, timeout=request["timeout"] + 30))
        # File transfer supports large write_file requests without command-line expansion.
        relative = ".runtime/tool-" + uuid.uuid4().hex + ".json"
        self.install_files(name, {relative: payload})
        launcher = "import io,sys,pathlib; p=pathlib.Path('/home/sprite/brood/" + relative + "'); sys.stdin=io.StringIO(p.read_text()); p.unlink(); exec(" + repr(script) + ")"
        return json.loads(self.exec(name, ["python3", "-c", launcher], timeout=request["timeout"] + 30))

    def get(self, name: str):
        return self.api("GET", f"/v1/sprites/{safe_name(name)}")

    def api(self, method: str, path: str, data=None, *, timeout=90):
        if type(timeout) is not int or not 1<=timeout<=300:
            raise ValueError("invalid API deadline")
        args = ["api", path, "--", "--request", method, "--max-time", str(timeout), "--connect-timeout", "15", "--fail", "--silent", "--show-error"]
        if data is not None:
            args += ["--header", "Content-Type: application/json", "--data-binary", json.dumps(data)]
        output=self.call(args,timeout=timeout+30)
        try:
            return json.loads(output)
        except json.JSONDecodeError:
            return [json.loads(line) for line in output.splitlines() if line.strip()]

    def exec(self, name: str, argv: list[str], *, stdin=None, timeout=120):
        from .genome import SECRET
        if any(SECRET.search(part) for part in argv) or (stdin is not None and SECRET.search(stdin)):
            raise ValueError("credential-shaped input cannot enter a Sprite")
        if len(argv)>=3 and argv[0] in ("python3","python") and argv[1]=="-c" and stdin is not None:
            import base64
            if len(stdin.encode())>16000:
                raise AdapterError("large inputs require file transfer")
            code=base64.b64encode(argv[2].encode()).decode()
            data=base64.b64encode(stdin.encode()).decode()
            argv=[*argv[:2],"import base64,io,sys;sys.stdin=io.StringIO(base64.b64decode('"+data+"').decode());exec(base64.b64decode('"+code+"'))",*argv[3:]]
            stdin=None
        if len(argv)>=3 and argv[0] in ("python3","python") and argv[1]=="-c" and "\n" in argv[2]:
            import base64
            encoded=base64.b64encode(argv[2].encode()).decode()
            argv=[*argv[:2],"import base64;exec(base64.b64decode('"+encoded+"'))",*argv[3:]]
        return self.call(["exec", "-s", safe_name(name), "--no-port-forward", "--", *argv], stdin=stdin, timeout=timeout)

    def checkpoint(self, name: str) -> str:
        with self.runtime_hold(name):
            events=self.api("POST",f"/v1/sprites/{safe_name(name)}/checkpoint",{"comment":"BROOD before birth"},timeout=300)
        SpritesAPI._complete(events)
        match=re.search(r"\b(v\d+)\b",events[-1].get("data",""))
        if not match:
            raise AdapterError("CLI did not return checkpoint id")
        return match.group(1)

    def prune_checkpoints(self, name: str, keep: set[str]):
        safe_name(name)
        if not keep or any(not re.fullmatch(r"v\d+", item) for item in keep):
            raise ValueError("explicit retained checkpoints required")
        path=f"/v1/sprites/{name}/checkpoints"
        rows=self.api("GET",path)
        if not isinstance(rows,list) or any(not isinstance(row,dict) or not re.fullmatch(r"Current|v\d+",row.get("id","")) for row in rows):
            raise AdapterError("unknown checkpoint listing")
        versions={row["id"] for row in rows if row["id"]!="Current"}
        if not keep <= versions:
            raise AdapterError("required clean checkpoint absent")
        removed=versions-keep
        for version in sorted(removed,key=lambda v:int(v[1:])):
            self.call(["checkpoint","delete","--sprite",name,version])
        remaining=self.api("GET",path)
        if {row["id"] for row in remaining} - {"Current"} != keep:
            raise AdapterError("old checkpoint deletion unconfirmed")
        script="import pathlib,json; root=pathlib.Path('/.sprite/checkpoints'); old="+repr(sorted(removed))+"; print(json.dumps({'visible':[p.name for p in root.iterdir()], 'removed_still_accessible':[v for v in old if (root/v/'home/sprite/brood').exists()]}))"
        mounted=json.loads(self.exec(name,["python3","-c",script]))
        if set(mounted["visible"])-keep or mounted["removed_still_accessible"]:
            raise AdapterError("previous task checkpoints remain accessible")

    @contextmanager
    def runtime_hold(self, name: str, seconds=600):
        identity="brood-lifecycle-"+uuid.uuid4().hex
        command=["curl","--unix-socket","/.sprite/api.sock","--max-time","10","--silent","--show-error",
                 "--output","/dev/null","--write-out","%{http_code}"]
        status=self.exec(name,[*command,"--request","POST","http://sprite/v1/tasks","--header","Content-Type: application/json",
                               "--data-binary",json.dumps({"name":identity,"expire":seconds})],timeout=120).strip()
        if status!="201":
            raise AdapterError("runtime hold was not granted")
        try:
            yield
        finally:
            status=self.exec(name,[*command,"--request","DELETE","http://sprite/v1/tasks/"+identity],timeout=120).strip()
            if status not in ("200","204","404"):
                raise AdapterError("runtime hold release failed; finite expiry retained")

    def restore(self, name: str, checkpoint: str):
        if not re.fullmatch(r"v\d+", checkpoint):
            raise ValueError("invalid checkpoint")
        for attempt in range(2):
            try:
                with self.runtime_hold(name):
                    self._restore_active(name, checkpoint)
                return
            except AdapterError:
                if attempt == 1:
                    raise
                time.sleep(5)

    def _restore_active(self, name: str, checkpoint: str):
        if not re.fullmatch(r"v\d+", checkpoint):
            raise ValueError("invalid checkpoint")
        events=self.api("POST",f"/v1/sprites/{safe_name(name)}/checkpoints/{checkpoint}/restore",timeout=300)
        SpritesAPI._complete(events)
        # A restored spending database must never reuse a pre-restore global allocation.
        script="import pathlib,json; p=pathlib.Path('/home/sprite/brood/runtime_config.json'); d=json.loads(p.read_text()) if p.exists() else {}; d.pop('family_budget_lease',None); p.write_text(json.dumps(d)) if p.exists() else None"
        import inspect
        script+="\nfrom pathlib import Path\n"+inspect.getsource(revoke_restored_jobs)+"\nrevoke_restored_jobs(Path('/home/sprite/brood'))"
        self.exec(name,["python3","-c",script])

    def create_from_checkpoint(self,parent: str,checkpoint: str,child: str):
        if not re.fullmatch(r"v\d+",checkpoint):
            raise ValueError("invalid checkpoint")
        # Restore first: read-only checkpoint mounts are unavailable on some runtimes.
        self.restore(parent,checkpoint)
        script="""import pathlib,json,base64
root=pathlib.Path('/home/sprite/brood')
if not root.is_dir(): raise SystemExit('checkpoint workspace unavailable')
files={}
for path in root.rglob('*'):
 relative=path.relative_to(root)
 if relative.parts[0] not in ('brood','genomes','pyproject.toml','runtime_config.json'): continue
 if any(part.startswith('.') or part=='__pycache__' for part in relative.parts): continue
 if path.is_symlink(): raise SystemExit('symlink checkpoint file')
 if path.is_file(): files[relative.as_posix()]=path.read_text()
print(base64.b64encode(json.dumps(files).encode()).decode())
"""
        payload=self.exec(parent,["python3","-c",script]).strip()
        import base64
        files=json.loads(base64.b64decode(payload,validate=True))
        if not files or len(payload)>4_000_000:
            raise AdapterError("checkpoint workspace export missing or oversized")
        if "runtime_config.json" in files:
            configuration=json.loads(files["runtime_config.json"])
            configuration.pop("family_budget_lease",None)
            files["runtime_config.json"]=json.dumps(configuration)
        resource=self.broker_provisioner(child) if self.broker_provisioner else self.create(child, labels=("brood-model",))
        try:
            self.install_files(child,files)
        except Exception:
            self.destroy(child)
            raise
        return resource

    def prepare_child(self,genome,*,activate=False):
        from dataclasses import asdict
        from .genome import validate
        validate(genome)
        name=genome.meta["id"]
        folder="genomes/children/"+safe_name(name)
        self.install_files(name,{folder+"/prompt.md":genome.prompt,folder+"/memory.md":genome.memory,
                                 folder+"/tools.json":json.dumps(genome.tools),folder+"/meta.json":json.dumps(genome.meta),
                                 ".runtime/tasks.json":"{}"})
        code="import json,pathlib; p=pathlib.Path('/home/sprite/brood/runtime_config.json'); d=json.loads(p.read_text()) if p.exists() else {}; d.update(mode='queue',genome='"+folder+"',private_url_verified=False); p.write_text(json.dumps(d))"
        self.exec(name,["python3","-c",code])
        if activate:
            if genome.meta["birth_score"] is None:
                raise AdapterError("unapproved child activation")
            resource=self.get(name)
            if resource.get("url_settings",{}).get("auth")!="sprite":
                raise AdapterError("child task service requires private URL")
            self.exec(name,["python3","-c","import pathlib,json; p=pathlib.Path('/home/sprite/brood/runtime_config.json'); d=json.loads(p.read_text()); d['private_url_verified']=True; p.write_text(json.dumps(d))"])
            self.api("PUT",f"/v1/sprites/{name}/services/brood",{"cmd":"python3","args":["-m","brood.server","--runtime","runtime_config.json"],"dir":"/home/sprite/brood","needs":[],"http_port":8080})

    def install_files(self,name: str,files: dict[str,str]):
        import tempfile
        import zipfile
        from .genome import SECRET
        for relative in files:
            install_path(relative)
            if SECRET.search(files[relative]):
                raise ValueError("credential pattern in upload")
        remote="/tmp/brood-upload-"+uuid.uuid4().hex+".zip"
        with tempfile.TemporaryDirectory(prefix="brood-upload-") as directory:
            archive=Path(directory)/"app.zip"
            with zipfile.ZipFile(archive,"w",compression=zipfile.ZIP_DEFLATED) as output:
                output.writestr("files.json",json.dumps(files))
            path=f"/v1/sprites/{safe_name(name)}/fs/write?"+urlencode({"path":remote,"workingDir":"/","mkdir":"true"})
            self.call(["api",path,"--","--request","PUT","--max-time","90","--connect-timeout","15","--header","Content-Type: application/octet-stream",
                       "--data-binary","@"+str(archive),"--fail","--silent","--show-error"])
            script="import zipfile,json,pathlib; root=pathlib.Path('/home/sprite/brood'); files=json.loads(zipfile.ZipFile('"+remote+"').read('files.json')); [(p.parent.mkdir(parents=True,exist_ok=True),p.write_text(v)) for k,v in files.items() for p in [root/k]]; pathlib.Path('"+remote+"').unlink()"
            return self.exec(name,["python3","-c",script])

    def install_bytes(self,name: str,files: dict[str,bytes]):
        import base64
        from .genome import SECRET
        encoded={}
        for relative,content in files.items():
            install_path(relative)
            if not isinstance(content,bytes) or SECRET.search(content.decode("utf-8",errors="replace")):
                raise ValueError("invalid binary upload")
            encoded[relative]=base64.b64encode(content).decode()
        relative=".runtime/uploads/"+uuid.uuid4().hex+".json"
        self.install_files(name,{relative:json.dumps(encoded)})
        script="import pathlib,json,base64;root=pathlib.Path('/home/sprite/brood');p=root/'"+relative+"';data=json.loads(p.read_text());[(q.parent.mkdir(parents=True,exist_ok=True),q.write_bytes(base64.b64decode(v,validate=True))) for k,v in data.items() for q in [root/k]];p.unlink()"
        return self.exec(name,["python3","-c",script])

    def private_post(self,name: str,route: str,data: dict,*,timeout=200):
        if route not in ("/task","/courtship","/kill","/watch"):
            raise ValueError("unsupported private route")
        script="import urllib.request,json,sys; p=json.load(sys.stdin); req=urllib.request.Request('http://127.0.0.1:8080"+route+"',data=json.dumps(p['body']).encode(),headers={'Content-Type':'application/json'}); print(urllib.request.urlopen(req,timeout=p['timeout']-10).read().decode())"
        return json.loads(self.exec(name,["python3","-c",script],stdin=json.dumps({"body":data,"timeout":timeout}),timeout=timeout))

    def artifact(self,name: str,relative: str):
        if not re.fullmatch(r"\.runtime/candidates/[a-f0-9]{32}",relative):
            raise ValueError("invalid candidate artifact")
        script="""import pathlib,json,base64
root=pathlib.Path('/home/sprite/brood/RELATIVE')
files={}
for p in root.rglob('*'):
 r=p.relative_to(root)
 if any(s in ('.git','__pycache__','.pytest_cache') for s in r.parts): continue
 if p.is_symlink(): raise SystemExit('symlink artifact')
 if p.is_file(): files[r.as_posix()]=base64.b64encode(p.read_bytes()).decode()
print(json.dumps(files))
""".replace("RELATIVE",relative)
        return json.loads(self.exec(name,["python3","-c",script]))

    def connector_smoke(self,name: str,gateway: str,model: str,rate: float):
        Gateway(gateway)
        script="""import os,json,sys
os.chdir('/home/sprite/brood')
from brood.sprites_adapter import Gateway
from brood.llm import OpenRouter
from brood.ledger import Ledger
from brood.limits import Limits
from pathlib import Path
p=json.load(sys.stdin)
model=OpenRouter(Gateway(p['gateway']),p['model'],p['rate'])
ledger=Ledger(Path('.runtime/smoke-events.jsonl'))
limits=Limits(Path('.runtime/smoke-control'),ledger,spend_cap=.02)
reservation=limits.reserve_spend(model.reserve_cost(200))
reply=model.complete([{'role':'user','content':'Reply exactly BROOD_CONNECTOR_OK.'}],32)
limits.settle_spend(reservation,reply['cost_usd'])
if reply['content'].strip()!='BROOD_CONNECTOR_OK': raise SystemExit('connector smoke response invalid')
print(json.dumps({'verified':True,'model':model.model,'tokens':reply['tokens'],'cost_usd':reply['cost_usd']}))
"""
        return json.loads(self.exec(name,["python3","-c",script],stdin=json.dumps({"gateway":gateway,"model":model,"rate":rate})))

    def destroy(self, name: str):
        self.api("DELETE", f"/v1/sprites/{safe_name(name)}")


def sanitize_provider_result(value):
    from .genome import SECRET
    if isinstance(value,dict):
        return {key:("[redacted]" if key.lower() in {"authorization","api_key","token","secret","password","credentials"}
                     or key.lower().endswith("_token") else sanitize_provider_result(item)) for key,item in value.items()}
    if isinstance(value,list):
        return [sanitize_provider_result(item) for item in value]
    return SECRET.sub("[redacted]",value) if isinstance(value,str) else value


class SpriteGateway(Gateway):
    """Operator relay for provider operations; provider auth stays in Fly."""

    def __init__(self, cli: CLI, sprite: str, base_url: str):
        self.cli, self.sprite = cli, safe_name(sprite)
        super().__init__(base_url, self._remote)

    def _remote(self, method, url, data, headers):
        from .genome import SECRET
        if method not in ("GET", "POST", "PATCH", "PUT", "DELETE"):
            raise ValueError("unsupported provider method")
        payload=json.dumps({"gateway":self.base_url,"method":method,"path":url[len(self.base_url):],"data":data})
        if SECRET.search(payload):
            raise ValueError("credential-shaped provider payload refused")
        script="""import os,json,sys
os.chdir('/home/sprite/brood')
from brood.sprites_adapter import Gateway,AdapterError,sanitize_provider_result
from brood.genome import SECRET
p=json.load(sys.stdin)
try: result=Gateway(p['gateway']).request(p['method'],p['path'],p['data'])
except AdapterError as e: result={'_brood_transport_error':str(e)}
print(json.dumps(sanitize_provider_result(result)))
"""
        if len(payload.encode()) <= 16000:
            raw=self.cli.exec(self.sprite,["python3","-c",script],stdin=payload)
        else:
            relative=".runtime/provider/"+uuid.uuid4().hex+".json"
            self.cli.install_files(self.sprite,{relative:payload})
            launcher="import io,sys,pathlib; p=pathlib.Path('/home/sprite/brood/"+relative+"'); sys.stdin=io.StringIO(p.read_text()); p.unlink(); exec("+repr(script)+")"
            raw=self.cli.exec(self.sprite,["python3","-c",launcher])
        result=json.loads(raw)
        if isinstance(result,dict) and "_brood_transport_error" in result:
            status=re.search(r"upstream HTTP \d{3}",str(result["_brood_transport_error"]))
            raise AdapterError(status.group() if status else "provider request refused")
        return sanitize_provider_result(result)


class Peer:
    def __init__(self, base_url: str, transport=http, *, local=False):
        parsed = urlsplit(base_url)
        if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
            raise ValueError("invalid peer URL")
        if not (local and parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")) and (parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".sprites.app")):
            raise ValueError("HTTPS Sprite peer required")
        self.base_url, self.transport = base_url.rstrip("/"), transport

    def courtship(self, data):
        return self.transport("POST", self.base_url + "/courtship", data, {"Content-Type": "application/json"})

    def task(self, task_id: str):
        return self.transport("POST", self.base_url + "/task", {"task_id": task_id}, {"Content-Type": "application/json"})


class SpritePeer(Peer):
    """Summary-only courtship originates inside the parent's Sprite."""

    def __init__(self, cli: CLI, origin: str, base_url: str):
        self.cli,self.origin=cli,safe_name(origin)
        super().__init__(base_url,self._remote)

    def _remote(self,method,url,data,headers):
        from .server import validate_summary
        if method!="POST" or url!=self.base_url+"/courtship":
            raise ValueError("visitors may only send courtship summaries")
        validate_summary(data)
        script="""import os,json,sys
os.chdir('/home/sprite/brood')
from brood.sprites_adapter import Peer
p=json.load(sys.stdin)
print(json.dumps(Peer(p['url'].removesuffix('/courtship')).courtship(p['summary'])))
"""
        return json.loads(self.cli.exec(self.origin,["python3","-c",script],stdin=json.dumps({"url":url,"summary":data})))
