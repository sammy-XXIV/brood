from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from brood.github_adapter import HistoricalGit, PublicGitHub
from bench.make_tasks import materialize,validate_manifest
from bench.grade import Grader

ROOT=Path(__file__).resolve().parents[1]
SPECS=[
    ("optional-value","A","91de59c6c8abc8251e7af551cd4546cc964288af",3084,["src/click/core.py"],["tests/test_options.py"]),
    ("environment-flags","B","9caedb9206103dfb5465e1916bc2f13b9c10c0e4",2952,["src/click/core.py","src/click/types.py"],["tests/test_options.py"]),
    ("default-map-tuples","Mixed","3a3e0350b6a2ea3e799440d48e779acabcf44de9",2745,["src/click/core.py"],["tests/test_defaults.py::test_default_map_nargs"]),
]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--git-dir",type=Path,required=True)
    args=parser.parse_args()
    git=HistoricalGit(args.git_dir)
    github=PublicGitHub()
    manifest=[]
    for identifier,kind,commit,number,paths,targets in SPECS:
        issue=github.issue("pallets/click",number)
        if issue.get("pull_request") or not issue.get("body"):
            raise ValueError("original bug report missing")
        manifest.append({"id":identifier,"kind":kind,"split":"dev","repo":"pallets/click","commit":commit,
            "issue_url":issue["html_url"],"issue":issue["title"]+"\n\n"+issue["body"],"source_paths":paths,"targets":targets})
    validate_manifest(manifest,pilot=True)
    (ROOT/"bench/pilot_manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    report=[]
    for task in manifest:
        source=ROOT/"bench/tasks/dev"/task["id"]
        if not source.exists():
            materialize(task,git,source)
        try:
            grader=Grader(source,task["targets"],timeout=120)
            with tempfile.TemporaryDirectory(prefix="brood-reference-") as directory:
                for name,content in git.export(task["commit"]).items():
                    path=Path(directory)/name; path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(content)
                # Verify original fixed revision; never expose this directory to contestants.
                grade=grader.grade(Path(directory))
            report.append({"task_id":task["id"],"kind":task["kind"],"target_red":grader.baseline.target_red,
                           "reference_passed":grade["passed"],"reason":grade["reason"],"previously_passing_tests":len(grader.baseline.passing_tests)})
        except Exception as error:
            report.append({"task_id":task["id"],"kind":task["kind"],"error":type(error).__name__,"reference_passed":False})
    result={"scope":"Historical task/grader validation only; no model contestants and no benchmark claim","tasks":report}
    (ROOT/"bench/pilot_validation.json").write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if all(r["reference_passed"] for r in report) else 1)


if __name__=="__main__":
    main()
