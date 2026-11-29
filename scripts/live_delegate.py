from __future__ import annotations

import argparse
import json
from pathlib import Path

from bench.grade import snapshot
from bench.sprite_grade import SpriteGrader
from brood.delegate import VerifiedPatch, delegate
from brood.genome import load
from brood.github_adapter import GitHub
from brood.ledger import Ledger
from brood.limits import Limits, Refused
from brood.live import LiveRunner, tree_digest
from brood.mating import fingerprint
from brood.sprites_adapter import CLI, SpriteGateway, connector_url


def diff_changes(source: Path, candidate: Path) -> dict[str, str | None]:
    before = snapshot(source)
    after = snapshot(candidate)
    changes: dict[str, str | None] = {}
    for name in sorted(set(before) | set(after)):
        if name.startswith(".github/"):
            continue
        old = before.get(name)
        new = after.get(name)
        if old == new:
            continue
        if new is None:
            changes[name] = None
        else:
            try:
                changes[name] = new.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ValueError(f"non-UTF-8 changed file: {name}") from error
    return changes


def run_live_delegation(
    *,
    parent_folder: Path,
    child_folder: Path,
    frozen_parents: Path,
    parent_attempt: dict,
    issue_meta: dict,
    task_source: Path,
    task_targets: list[str],
    issue_text: str,
    execute_child,
    grade_candidate,
    github,
    limits: Limits,
    ledger: Ledger,
) -> dict:
    parent = load(parent_folder)
    child = load(child_folder)
    frozen_a = frozen_parents / "parent_a"
    frozen_b = frozen_parents / "parent_b"
    if not (frozen_a.is_dir() and frozen_b.is_dir()):
        raise Refused("frozen parents must be preserved before live delegation")
    if fingerprint(load(frozen_a)) != fingerprint(parent):
        raise Refused("frozen parent_a does not match live parent_a before delegation")

    task = {
        "id": issue_meta["task_id"],
        "repo": issue_meta["repo"],
        "base": issue_meta["branch"],
        "base_sha": issue_meta["base_sha"],
        "issue": issue_text,
    }

    def execute(task_id: str) -> dict:
        assert task_id == task["id"]
        outcome = execute_child(child, task)
        return outcome

    def verify(result: dict) -> VerifiedPatch | None:
        candidate = Path(result["candidate"])
        grade = grade_candidate(candidate)
        if not isinstance(grade, dict) or grade.get("passed") is not True:
            return None
        changes = diff_changes(task_source, candidate)
        if not changes:
            return None
        return VerifiedPatch(base_sha=task["base_sha"], changes=changes)

    return delegate(
        parent_attempt,
        parent,
        child,
        task,
        execute,
        verify,
        github,
        limits,
        ledger,
        parent_folder=parent_folder,
    )


def main():
    parser = argparse.ArgumentParser(description="Live HTTPS delegation -> independent grade -> GitHub PR")
    parser.add_argument("--cli", default="C:/Users/Dell/.cache/brood-sprite-cli/sprite.exe")
    parser.add_argument("--org", default="samsonsamuel531-gmail-com")
    parser.add_argument("--parent-genome", type=Path, default=Path("genomes/parent_a"))
    parser.add_argument("--child-genome", type=Path, required=True)
    parser.add_argument("--frozen-parents", type=Path, default=Path("bench/frozen_parents"))
    parser.add_argument("--parent-attempt", type=Path, default=Path(".runtime/parent_a_learned_demo.json"))
    parser.add_argument("--issue-meta", type=Path, default=Path(".runtime/demo_issue.json"))
    parser.add_argument("--manifest", type=Path, default=Path(".runtime/dev_gate_manifest.json"))
    parser.add_argument("--task-root", type=Path, default=Path(".runtime/final_candidates"))
    parser.add_argument("--worker", type=Path, default=Path(".runtime/clean_worker4.json"))
    parser.add_argument("--judge", type=Path, default=Path(".runtime/judge_base.json"))
    parser.add_argument("--control", type=Path, default=Path(".runtime/live-control"))
    parser.add_argument("--ledger", type=Path, default=Path(".runtime/live-events.jsonl"))
    parser.add_argument("--output", type=Path, default=Path("evidence/delegation_live.json"))
    args = parser.parse_args()

    ledger = Ledger(args.ledger)
    limits = Limits(args.control, ledger)
    cli = CLI(args.cli, args.org)
    issue_meta = json.loads(args.issue_meta.read_text())
    parent_attempt = json.loads(args.parent_attempt.read_text())
    manifest = json.loads(args.manifest.read_text())
    row = next(r for r in manifest if r["id"] == issue_meta["task_id"])
    source = args.task_root / row["id"] / "source"
    source_sha = tree_digest(snapshot(source))
    worker_cfg = json.loads(args.worker.read_text())
    judge_cfg = json.loads(args.judge.read_text())
    child = load(args.child_genome)
    broker = child.meta["id"]

    discovery = json.loads(
        cli.exec(broker, ["curl", "--fail", "--silent", "--max-time", "20", "https://api.sprites.dev/v1/gateway/list"])
    )
    github = GitHub(SpriteGateway(cli, broker, connector_url(discovery, "github")))
    openrouter_url = connector_url(discovery, "openrouter")
    live_issue = github.issue(issue_meta["repo"], issue_meta["issue_number"])
    issue_text = f"{live_issue['title']}\n\n{live_issue.get('body') or ''}"

    runner = LiveRunner(cli, Path.cwd(), worker_cfg, limits, ledger)
    grader = SpriteGrader(
        source,
        row["targets"],
        cli=cli,
        worker=judge_cfg["worker"],
        checkpoint=judge_cfg["checkpoint"],
        limits=limits,
        ledger=ledger,
        python=judge_cfg["python"],
    )

    def execute_child(child_genome, task):
        res = runner.run(
            child_genome,
            {"id": task["id"], "source": str(source), "source_sha256": source_sha, "issue": task["issue"], "split": "dev"},
            gateway=openrouter_url,
            broker=broker,
            purpose="task",
        )
        return res

    outcome = run_live_delegation(
        parent_folder=args.parent_genome,
        child_folder=args.child_genome,
        frozen_parents=args.frozen_parents,
        parent_attempt=parent_attempt,
        issue_meta=issue_meta,
        task_source=source,
        task_targets=row["targets"],
        issue_text=issue_text,
        execute_child=execute_child,
        grade_candidate=grader.grade,
        github=github,
        limits=limits,
        ledger=ledger,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(outcome, indent=2))
    print(json.dumps(outcome, indent=2))


if __name__ == "__main__":
    main()
