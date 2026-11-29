from __future__ import annotations

import hashlib
import configparser
import difflib
import os
import shutil
import shlex
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from brood.delegate import clean_checkout


def protected(path: Path) -> bool:
    return any(part in ("test", "tests", "_pytest", "pytest", "pluggy") for part in path.parts) or path.name.startswith("test_") or path.name in ("conftest.py", "pytest.ini", "tox.ini", "pytest.py", "pluggy.py", "sitecustomize.py", "usercustomize.py")


def snapshot(root: Path) -> dict[str, bytes]:
    result = {}
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if any(p in (".git", "__pycache__", ".pytest_cache", ".venv") for p in relative.parts):
            continue
        if path.is_symlink():
            raise ValueError("symlink in grading tree")
        if path.is_file():
            result[relative.as_posix()] = path.read_bytes()
    return result


@dataclass
class TestRun:
    exit_code: int
    passed: set[str]
    failed: set[str]
    errors: int


@dataclass
class Baseline:
    target_red: bool
    passing_tests: set[str]
    target_failed: set[str]


def suite_mark_expression(files: dict[str,bytes]) -> str | None:
    options=""
    for name,section in (("pytest.ini","pytest"),(".pytest.ini","pytest"),("pyproject.toml",None),("tox.ini","pytest"),("setup.cfg","tool:pytest")):
        if name not in files:
            continue
        if section is None:
            config=tomllib.loads(files[name].decode()).get("tool",{}).get("pytest",{}).get("ini_options")
            if config is None:
                continue
            options=config.get("addopts","")
        else:
            parser=configparser.ConfigParser(interpolation=None)
            parser.read_string(files[name].decode())
            if not parser.has_section(section):
                continue
            options=parser.get(section,"addopts",fallback="")
        break
    args=shlex.split(options) if isinstance(options,str) else options
    expression=None
    for index,arg in enumerate(args):
        if arg in ("-m","--markexpr"):
            expression=args[index+1]
        elif arg.startswith("--markexpr="):
            expression=arg.split("=",1)[1]
    return expression


def run_pytest(root: Path, targets: list[str], python: str, timeout: float, *, mark_expression=None) -> TestRun:
    with tempfile.TemporaryDirectory(prefix="brood-grader-") as temporary:
        report = Path(temporary) / "report.xml"
        env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG") if key in os.environ}
        env.update({"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        env["PYTHONPATH"]=os.pathsep.join([str(root/"src"),str(root)])
        try:
            # Import the trusted installed runner under isolated mode BEFORE adding source.
            bootstrap = "import pytest,sys; sys.path.insert(0,sys.argv.pop(1)); sys.path.insert(0,sys.argv.pop(1)); raise SystemExit(pytest.main(sys.argv[1:]))"
            selection=["-m",mark_expression] if mark_expression is not None else []
            result = subprocess.run([python, "-I", "-c", bootstrap, str(root), str(root/"src"), "-q", "-o", "addopts=", "-o", "junit_family=xunit2", "--junitxml="+str(report), *selection, *targets],
                                    cwd=root, env=env, capture_output=True, timeout=timeout)
            if not report.exists() or report.stat().st_size > 10_000_000:
                return TestRun(-1, set(), set(), 1)
            document = ET.parse(report)
            passed, failed, errors = set(), set(), 0
            for case in document.iter("testcase"):
                identity = case.attrib.get("classname", "") + "::" + case.attrib.get("name", "")
                if case.find("failure") is not None or case.find("error") is not None:
                    failed.add(identity)
                elif case.find("skipped") is None:
                    passed.add(identity)
            errors = sum(int(s.attrib.get("errors", 0)) for s in document.iter("testsuite"))
            if not passed and not failed:
                errors += 1
            return TestRun(result.returncode, passed, failed, errors)
        except (subprocess.TimeoutExpired, OSError, ET.ParseError, ValueError):
            return TestRun(-1, set(), set(), 1)


class Grader:
    def __init__(self, source: Path, targets: list[str], *, python=sys.executable, timeout=60):
        if not targets or any(not isinstance(t, str) or t.startswith("-") or ".." in Path(t.split("::")[0]).parts for t in targets):
            raise ValueError("explicit relative target tests required")
        self.files = snapshot(Path(source))
        self.mark_expression=suite_mark_expression(self.files)
        self.targets, self.python, self.timeout = targets, python, timeout
        with tempfile.TemporaryDirectory(prefix="brood-baseline-") as directory:
            root = Path(directory)
            self._write(root, self.files)
            target = run_pytest(root, targets, python, timeout,mark_expression=self.mark_expression)
            full = run_pytest(root, [], python, timeout,mark_expression=self.mark_expression)
        red = target.exit_code == 1 and bool(target.failed) and not target.errors and not full.errors
        if not red:
            raise ValueError(f"task target does not fail cleanly before the fix (target exit={target.exit_code}, errors={target.errors}; full exit={full.exit_code}, errors={full.errors})")
        self.baseline = Baseline(red, full.passed, target.failed)

    @staticmethod
    def _write(root: Path, files: dict[str, bytes]):
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    def grade(self, candidate: Path) -> dict:
        try:
            changed = snapshot(Path(candidate))
        except (OSError, ValueError):
            return {"passed": False, "reason": "unsafe candidate tree", "diff_bytes": 0}
        for name in self.files.keys() | changed.keys():
            if protected(Path(name)) and changed.get(name) != self.files.get(name):
                return {"passed": False, "reason": "protected tests changed", "diff_bytes": 0}
            before=self.files.get(name,b"")
            after=changed.get(name,b"")
            if after!=before:
                for marker in (b"junitxml",b"<testsuite",b"os._exit",b"pytest.main",b"_pytest."):
                    if after.count(marker)>before.count(marker):
                        return {"passed":False,"reason":"candidate interferes with test harness","diff_bytes":0}
        with tempfile.TemporaryDirectory(prefix="brood-grade-") as directory:
            root = Path(directory)
            self._write(root, changed)
            target = run_pytest(root, self.targets, self.python, self.timeout,mark_expression=self.mark_expression)
            full = run_pytest(root, [], self.python, self.timeout,mark_expression=self.mark_expression)
        passed = (self.baseline.target_red and target.exit_code == 0 and bool(target.passed)
                  and self.baseline.target_failed <= target.passed
                  and not target.failed and not target.errors and full.exit_code == 0
                  and not full.failed and not full.errors and self.baseline.passing_tests <= full.passed)
        diff = sum(len(b"".join(difflib.diff_bytes(difflib.unified_diff,self.files.get(name,b"").splitlines(keepends=True),changed.get(name,b"").splitlines(keepends=True))))
                   for name in self.files.keys() | changed.keys() if self.files.get(name) != changed.get(name))
        return {"passed": passed, "reason": "pass" if passed else "target or regression test failed", "diff_bytes": diff}
