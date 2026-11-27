from __future__ import annotations

import base64
import re
from pathlib import Path
from .sprites_adapter import Gateway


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

    def open_pr(self, repo: str, title: str, body: str, head: str, base: str = "main"):
        return self.gateway.request("POST", f"/repos/{repository(repo)}/pulls", {
            "title": title, "body": body, "head": head, "base": base})

    def publish(self, repo: str, branch: str, base: str, changes: dict[str, str | None]):
        """Create a commit via Git Database API; no git credential helper required."""
        prefix = f"/repos/{repository(repo)}/git"
        ref = self.gateway.request("GET", prefix + "/ref/heads/" + base)
        parent = ref["object"]["sha"]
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

    def publish(self, repo: str, branch: str, base: str, changes: dict):
        self.published.append({"repo": repository(repo), "branch": branch, "changes": changes})

    def open_pr(self, repo: str, title: str, body: str, head: str, base: str = "main"):
        result = {"html_url": f"https://example.invalid/{repository(repo)}/pull/{len(self.prs)+1}", "fake": True}
        self.prs.append(result)
        return result
