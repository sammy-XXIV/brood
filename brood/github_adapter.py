from __future__ import annotations

import base64
import re
import io
import subprocess
import tarfile
from pathlib import Path
from .sprites_adapter import Gateway, http, AdapterError, safe_name


def repository(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value) or ".." in value:
        raise ValueError("invalid repository")
    return value


class GitHub:
    is_fake = False

    def __init__(self, gateway: Gateway):
        self.gateway = gateway

    def issues(self, repo: str):
        return self.gateway.request("GET", f"/repos/{repository(repo)}/issues?state=open&per_page=20")

    def issue(self, repo: str, number: int):
        return self.gateway.request("GET", f"/repos/{repository(repo)}/issues/{int(number)}")

    def project_fork(self, source: str, name: str):
        repository(source);safe_name(name)
        if not name.startswith("brood-"):
            raise ValueError("project fork name required")
        owner=self.gateway.request("GET","/user")["login"]
        target=repository(owner+"/"+name)
        try:
            fork=self.gateway.request("GET","/repos/"+target)
        except AdapterError as error:
            if str(error)!="upstream HTTP 404":
                raise
            fork=self.gateway.request("POST","/repos/"+source+"/forks",{"name":name,"default_branch_only":False})
        if fork.get("full_name")!=target or fork.get("fork") is not True or fork.get("parent",{}).get("full_name")!=source:
            raise ValueError("project fork ownership or source mismatch")
        return fork

    def create_issue(self, repo: str, title: str, body: str):
        return self.gateway.request("POST",f"/repos/{repository(repo)}/issues",{"title":title,"body":body})

    def open_pr(self, repo: str, title: str, body: str, head: str, base: str = "main"):
        return self.gateway.request("POST", f"/repos/{repository(repo)}/pulls", {
            "title": title, "body": body, "head": head, "base": base})

    def publish(self, repo: str, branch: str, base: str, changes: dict[str, str | None], *, expected_base: str):
        """Create a commit via Git Database API; no git credential helper required."""
        prefix = f"/repos/{repository(repo)}/git"
        ref = self.gateway.request("GET", prefix + "/ref/heads/" + base)
        parent = ref["object"]["sha"]
        if parent!=expected_base:
            raise ValueError("repository moved since graded checkout")
        commit = self.gateway.request("GET", prefix + "/commits/" + parent)
        tree = []
        for path, content in changes.items():
            if Path(path).is_absolute() or ".." in Path(path).parts or path.startswith(".git"):
                raise ValueError("unsafe changed path")
            tree.append({"path": path, "mode": "100644", "type": "blob", **({"sha": None} if content is None else {"content": content})})
        new_tree = self.gateway.request("POST", prefix + "/trees", {"base_tree": commit["tree"]["sha"], "tree": tree})
        new_commit = self.gateway.request("POST", prefix + "/commits", {"message": "BROOD: verified issue fix", "tree": new_tree["sha"], "parents": [parent]})
        return self.gateway.request("POST", prefix + "/refs", {"ref": "refs/heads/" + branch, "sha": new_commit["sha"]})


class LocalFake:
    is_fake = True

    def __init__(self):
        self.prs: list[dict] = []
        self.published: list[dict] = []

    def publish(self, repo: str, branch: str, base: str, changes: dict, *, expected_base: str):
        self.published.append({"repo": repository(repo), "branch": branch, "changes": changes})

    def open_pr(self, repo: str, title: str, body: str, head: str, base: str = "main"):
        result = {"html_url": f"https://example.invalid/{repository(repo)}/pull/{len(self.prs)+1}", "fake": True}
        self.prs.append(result)
        return result


class HistoricalGit:
    """Controller-only reader for a public bare repository; never uploaded to agents."""
    def __init__(self, git_dir: Path):
        self.git_dir = Path(git_dir).resolve()

    def command(self, args: list[str]) -> bytes:
        result = subprocess.run(["git", "--git-dir="+str(self.git_dir), *args], capture_output=True, timeout=60)
        if result.returncode:
            raise ValueError("historical git read failed")
        return result.stdout

    def parents(self, commit: str) -> list[str]:
        return self.command(["rev-list", "--parents", "-n", "1", commit]).decode().split()[1:]

    def changed(self, before: str, after: str) -> list[str]:
        return self.command(["diff", "--name-only", before, after]).decode().splitlines()

    def file(self, commit: str, name: str) -> bytes | None:
        try:
            return self.command(["show", commit+":"+name])
        except ValueError:
            if name not in self.command(["ls-tree", "-r", "--name-only", commit]).decode().splitlines():
                return None
            raise

    def export(self, commit: str) -> dict[str, bytes]:
        result = {}
        with tarfile.open(fileobj=io.BytesIO(self.command(["archive", "--format=tar", commit]))) as archive:
            for member in archive:
                if member.isdir():
                    continue
                if not member.isfile() or member.name.startswith("/") or ".." in Path(member.name).parts or ".git" in Path(member.name).parts:
                    raise ValueError("unsafe historical archive entry")
                result[member.name] = archive.extractfile(member).read()
        return result


class PublicGitHub:
    """Read-only provenance discovery on the operator computer, without credentials."""
    def issue(self,repo: str,number: int):
        return http("GET",f"https://api.github.com/repos/{repository(repo)}/issues/{int(number)}",None,
                    {"User-Agent":"brood-provenance","Accept":"application/vnd.github+json"})
