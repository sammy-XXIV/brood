from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from .genome import append_lesson, save
from .limits import Refused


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
    if parent_result.get("tests_passed") is not False:
        refuse("parent must fail tests before delegating")
    if child.meta["birth_score"] is None or not limits.is_active(child.meta["id"]) or not child.meta["parents"]:
        refuse("child has not passed birth gate")
    if not {"id", "repo", "base", "issue"} <= set(task):
        refuse("incomplete task")
    ledger.log("delegation_started", child=child.meta["id"], task_id=task["id"])
    result = execute(task["id"])
    if not isinstance(result, dict) or result.get("tests_passed") is not True or result.get("result") != "solved" or verify(result) is not True:
        refuse("independent grader did not confirm task")
    changes = result.get("changes")
    if not isinstance(changes, dict) or not changes:
        refuse("no reviewable changes")
    limits.check()
    branch = "brood/" + child.meta["id"] + "-" + uuid.uuid4().hex[:8]
    github.publish(task["repo"], branch, task["base"], changes)
    limits.check()
    pr = github.open_pr(task["repo"], "BROOD: " + task["issue"].splitlines()[0][:100],
                        "Verified by controller tests. Agent: " + child.meta["id"] + "\n\n" + task["issue"][:1000], branch, task["base"])
    lesson = str(result.get("lesson", ""))[:180]
    if lesson:
        append_lesson(parent, lesson)
        if parent_folder:
            save(parent, Path(parent_folder))
    outcome = {"result": pr["html_url"], "tests_passed": True, "lesson": lesson, "fake": github.is_fake}
    ledger.log("delegation_completed", task_id=task["id"], child=child.meta["id"], **outcome)
    return outcome
