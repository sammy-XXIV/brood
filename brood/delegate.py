from __future__ import annotations

import shutil
import uuid
import hashlib
import json
import re
from dataclasses import dataclass
from types import MappingProxyType
from pathlib import Path
from .genome import append_lesson, save
from .limits import Refused


@dataclass(frozen=True)
class VerifiedPatch:
    """Constructed only by the trusted controller after grading a pulled artifact."""
    base_sha: str
    changes: dict

    def __post_init__(self):
        if not re.fullmatch(r"[a-f0-9]{40}",self.base_sha) or not self.changes:
            raise ValueError("verified commit and changes required")
        object.__setattr__(self,"changes",MappingProxyType(dict(self.changes)))

    @property
    def digest(self):
        return hashlib.sha256(json.dumps(dict(self.changes),sort_keys=True,separators=(",", ":")).encode()).hexdigest()


def clean_checkout(source: Path, target: Path):
    source, target = Path(source).resolve(), Path(target).resolve()
    if target.exists() or target.is_relative_to(source):
        raise ValueError("fresh independent checkout required")
    for path in source.rglob("*"):
        if ".git" in path.relative_to(source).parts:
            continue
        if path.is_symlink():
            raise ValueError("symlink in source checkout")
    shutil.copytree(source, target, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".env*", ".brood-*"))


def delegate(parent_result: dict, parent, child, task: dict, execute, verify, github, limits, ledger, parent_folder=None) -> dict:
    def refuse(reason):
        ledger.log("delegation_refused", reason=reason, child=child.meta["id"])
        raise Refused(reason)

    limits.check()
    if parent_result.get("tests_passed") is not False or parent_result.get("tests_ran") is not True or parent_result.get("test_exit_code") != 1:
        refuse("parent must execute and fail tests before delegating")
    proof=next((event for event in ledger.read() if event["event"]=="task_result" and event.get("agent")==parent.meta["id"] and event.get("run_id")==parent_result.get("run_id") and event.get("task_id")==task.get("id") and event.get("tests_ran") is True and event.get("test_exit_code")==1),None)
    if proof is None:
        refuse("controller has no failed-test evidence for this task")
    if child.meta["birth_score"] is None or not limits.is_active(child.meta["id"]) or not child.meta["parents"]:
        refuse("child has not passed birth gate")
    if not {"id", "repo", "base", "base_sha", "issue"} <= set(task):
        refuse("incomplete task")
    ledger.log("delegation_started", child=child.meta["id"], task_id=task["id"])
    result = execute(task["id"])
    if not isinstance(result, dict) or result.get("tests_passed") is not True or result.get("result") != "solved":
        refuse("independent grader did not confirm task")
    verified=verify(result)
    if not isinstance(verified,VerifiedPatch) or verified.base_sha!=task["base_sha"]:
        refuse("independent grader did not bind artifact to expected base")
    changes=dict(verified.changes)
    limits.check()
    branch = "brood/" + child.meta["id"] + "-" + uuid.uuid4().hex[:8]
    github.publish(task["repo"], branch, task["base"], changes, expected_base=verified.base_sha)
    limits.check()
    pr = github.open_pr(task["repo"], "BROOD: " + task["issue"].splitlines()[0][:100],
                        "Verified by controller tests. Agent: " + child.meta["id"] + "\n\n" + task["issue"][:1000], branch, task["base"])
    lesson = str(result.get("lesson", ""))[:180]
    if lesson:
        append_lesson(parent, lesson)
        if parent_folder:
            save(parent, Path(parent_folder))
    outcome = {"result": pr["html_url"], "tests_passed": True, "lesson": lesson, "fake": github.is_fake}
    ledger.log("delegation_completed", task_id=task["id"], child=child.meta["id"], artifact_hash=verified.digest, base_sha=verified.base_sha, **outcome)
    return outcome
