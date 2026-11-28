from __future__ import annotations

import argparse
import os
import re
from pathlib import Path
from .genome import SECRET

ASSIGNMENT = re.compile(rb"(?i)(?:api_key|access_token|secret_key|password)\s*[=:]\s*[\"']?([A-Za-z0-9_+/=-]{20,})")


def scan(root: Path, environment=None) -> list[str]:
    root = Path(root).resolve()
    found = []
    for path in root.rglob("*"):
        if any(p in (".git", ".venv", "__pycache__", ".pytest_cache") for p in path.relative_to(root).parts):
            continue
        if path.is_symlink():
            found.append("symlink:" + str(path.relative_to(root)))
            continue
        if not path.is_file():
            continue
        try:
            data = path.read_bytes()
            if SECRET.search(data.decode("utf-8", errors="replace")) or ASSIGNMENT.search(data):
                found.append("file:" + str(path.relative_to(root)))
        except OSError:
            found.append("unreadable:" + str(path.relative_to(root)))
    for key, value in (os.environ if environment is None else environment).items():
        if SECRET.search(str(value)) or (re.search(r"(?:TOKEN|SECRET|API_KEY|PASSWORD)", key) and value):
            found.append("env:" + key)
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--files-only",action="store_true",help="scan repository files without inspecting the operator environment")
    args = parser.parse_args()
    findings = scan(Path(args.root),environment={} if args.files_only else None)
    for finding in findings:
        print(finding)
    print(f"credential-pattern findings: {len(findings)}; scope: workspace"+("" if args.files_only else " and current process environment"))
    raise SystemExit(1 if findings else 0)


if __name__ == "__main__":
    main()
