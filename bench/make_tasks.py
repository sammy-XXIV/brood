from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import tarfile
from collections import Counter
from pathlib import Path

from brood.github_adapter import repository, HistoricalGit
from brood.sprites_adapter import safe_name


def validate_manifest(rows: list[dict], *, pilot=False) -> list[dict]:
    if not isinstance(rows, list) or len(rows) != (3 if pilot else 24):
        raise ValueError("three pilot tasks or 24 full tasks required")
    ids, commits, reports = set(), set(), set()
    for row in rows:
        if not {"id", "kind", "split", "repo", "commit", "issue_url", "issue", "targets", "source_paths"} <= set(row):
            raise ValueError("task provenance incomplete")
        safe_name(row["id"])
        repository(row["repo"])
        if row["kind"] not in ("A", "B", "Mixed") or row["split"] not in ("dev", "heldout"):
            raise ValueError("invalid kind or split")
        if not re.fullmatch(r"[a-f0-9]{40}", row["commit"]) or not re.fullmatch(r"https://github.com/"+re.escape(row["repo"])+r"/issues/\d+", row["issue_url"]):
            raise ValueError("historical commit and original issue required")
        if row["id"] in ids or row["commit"] in commits or row["issue_url"] in reports:
            raise ValueError("tasks must have distinct ids, fixes and bug reports")
        ids.add(row["id"]); commits.add(row["commit"]); reports.add(row["issue_url"])
        if not isinstance(row["issue"], str) or not row["issue"].strip() or not row["targets"] or not row["source_paths"]:
            raise ValueError("issue, targets and source paths required")
        for name in [*row["source_paths"], *(t.split("::")[0] for t in row["targets"])]:
            if Path(name).is_absolute() or ".." in Path(name).parts or name.startswith("-"):
                raise ValueError("unsafe manifest path")
    if not pilot:
        if Counter(r["kind"] for r in rows) != {"A":8,"B":8,"Mixed":8}:
            raise ValueError("eight tasks in each group required")
        if Counter(r["kind"] for r in rows if r["split"] == "heldout") != {"A":3,"B":2,"Mixed":3}:
            raise ValueError("held-out split must be 3 A / 2 B / 3 Mixed")
    elif any(r["split"] != "dev" for r in rows):
        raise ValueError("pilot may only use dev tasks")
    return rows


def materialize(row: dict, git: HistoricalGit, destination: Path):
    destination = Path(destination)
    if destination.exists():
        raise ValueError("task destination already exists")
    parents = git.parents(row["commit"])
    if len(parents) != 1:
        raise ValueError("task fix must have exactly one parent")
    changed = git.changed(parents[0], row["commit"])
    if not all(path in changed for path in row["source_paths"]) or not any(t.split("::")[0] in changed for t in row["targets"]):
        raise ValueError("fix must change source and add/change exposing regression test")
    files = git.export(row["commit"])
    for name in row["source_paths"]:
        previous = git.file(parents[0], name)
        if previous is None:
            files.pop(name, None)
        else:
            files[name] = previous
    destination.mkdir(parents=True)
    for name, content in files.items():
        path = destination / name
        if not path.resolve().is_relative_to(destination.resolve()) or ".git" in Path(name).parts:
            raise ValueError("unsafe export")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    # Provenance stays next to, never in, the agent-visible checkout.
    destination.with_suffix(".json").write_text(json.dumps(row, indent=2), encoding="utf-8")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--git-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("bench/tasks"))
    parser.add_argument("--pilot", action="store_true")
    args=parser.parse_args()
    rows=validate_manifest(json.loads(args.manifest.read_text()), pilot=args.pilot)
    git=HistoricalGit(args.git_dir)
    for row in rows:
        materialize(row,git,args.output / row["split"] / row["id"])
    print(f"Materialized {len(rows)} historical tasks; grading validation is still required.")


if __name__ == "__main__":
    main()
