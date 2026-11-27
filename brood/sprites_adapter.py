from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler


class AdapterError(RuntimeError):
    pass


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


class SpritesAPI:
    """Operator-side only. Never instantiate or upload its credential source in a Sprite."""

    def __init__(self, token_source: Callable[[], str], transport: Callable = http):
        if os.environ.get("SPRITE") or Path("/.sprite/api.sock").exists():
            raise AdapterError("control-plane client forbidden inside Sprite")
        self.token_source = token_source
        self.transport = transport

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

    def __init__(self, executable="sprite", org=None):
        if os.environ.get("SPRITE") or Path("/.sprite/api.sock").exists():
            raise AdapterError("control-plane CLI forbidden inside Sprite")
        self.executable, self.org = executable, org

    def call(self, args: list[str], *, stdin: str | None = None, timeout=120) -> str:
        argv = [self.executable] + (["-o", self.org] if self.org else []) + args
        try:
            result = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            raise AdapterError("Sprites CLI unavailable or timeout") from None
        if result.returncode:
            raise AdapterError("Sprites CLI failed; authentication or access may be required")
        return result.stdout

    def create(self, name: str):
        self.call(["create", safe_name(name)])
        return self.get(name)

    def get(self, name: str):
        return self.api("GET", f"/v1/sprites/{safe_name(name)}")

    def api(self, method: str, path: str, data=None):
        args = ["api", path, "--", "--request", method]
        if data is not None:
            args += ["--header", "Content-Type: application/json", "--data-binary", json.dumps(data)]
        return json.loads(self.call(args))

    def exec(self, name: str, argv: list[str], *, stdin=None, timeout=120):
        return self.call(["exec", "-s", safe_name(name), "--no-port-forward", "--", *argv], stdin=stdin, timeout=timeout)

    def checkpoint(self, name: str) -> str:
        # CLI returns progress text; ID must be explicit, never inferred from a list race.
        output = self.call(["checkpoint", "create", "-s", safe_name(name)])
        matches = re.findall(r"\b(v\d+)\b", output)
        if not matches:
            raise AdapterError("CLI did not return checkpoint id")
        return matches[-1]

    def restore(self, name: str, checkpoint: str):
        if not re.fullmatch(r"v\d+", checkpoint):
            raise ValueError("invalid checkpoint")
        self.call(["restore", checkpoint, "-s", safe_name(name)])

    def destroy(self, name: str):
        self.api("DELETE", f"/v1/sprites/{safe_name(name)}")
