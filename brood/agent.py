from __future__ import annotations

import json
import math
import os
import signal
import subprocess
import time
import uuid
from itertools import islice
from pathlib import Path

from .genome import Genome, validate, SECRET
from .ledger import Ledger, redact


class Workspace:
    def __init__(self, root: Path, test_command: list[str], *, allow_shell: bool = False, stop=lambda: False, execution=None):
        self.root = Path(root).resolve(strict=True)
        if not test_command or not all(isinstance(arg, str) for arg in test_command):
            raise ValueError("test command required")
        self.test_command = test_command
        self.allow_shell, self.stop = allow_shell, stop
        self.execution=execution

    def path(self, name: str, write=False) -> Path:
        relative = Path(name)
        if relative.is_absolute() or any(part in ("..", ".git") for part in relative.parts):
            raise ValueError("path outside workspace")
        if write and (any(part in ("tests", "test") for part in relative.parts) or relative.name.startswith("test_") or relative.name in ("conftest.py", "pytest.ini", "tox.ini")):
            raise ValueError("protected grader/test path")
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError("path outside workspace")
        return path

    def read_file(self, path: str, start_line=1, max_lines=80) -> str:
        target = self.path(path)
        if type(start_line) is not int or not 1<=start_line<=100_000 or type(max_lines) is not int or not 1<=max_lines<=200:
            raise ValueError("invalid file range")
        if not target.is_file():
            return f"error: file not found: {path}"
        if target.stat().st_size > 1_000_000:
            raise ValueError("file too large")
        with target.open(encoding="utf-8") as stream:
            return str(redact("".join(islice(stream,start_line-1,start_line-1+max_lines))))

    def write_file(self, path: str, content: str) -> str:
        if not isinstance(content, str) or len(content) > 64_000 or SECRET.search(content):
            raise ValueError("invalid file content")
        target = self.path(path, write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return "written"

    def edit_file(self, path: str, old_text: str, new_text: str) -> str:
        if not isinstance(old_text, str) or not old_text or not isinstance(new_text, str) or len(new_text) > 64_000 or SECRET.search(new_text):
            raise ValueError("invalid edit content")
        target = self.path(path, write=True)
        if not target.is_file():
            return "error: file not found"
        current = target.read_text(encoding="utf-8")
        count = current.count(old_text)
        if count == 0:
            return "error: old_text not found"
        if count > 1:
            return f"error: old_text matched {count} times; provide more surrounding lines"
        updated = current.replace(old_text, new_text, 1)
        if len(updated) > 500_000:
            raise ValueError("edited file too large")
        target.write_text(updated, encoding="utf-8")
        return "edited"

    def search_files(self, query: str, path: str = "src") -> str:
        if not isinstance(query, str) or not query or len(query) > 200:
            return "error: invalid query"
        base = self.root if not path or path == "." else self.path(path)
        if not base.exists():
            return f"error: path not found: {path}"
        hits = []
        files = [base] if base.is_file() else sorted(base.rglob("*.py"))
        for f in files:
            if any(p in (".git", "__pycache__", ".pytest_cache", ".venv") for p in f.parts):
                continue
            try:
                for lineno, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if query in line:
                        hits.append(f"{f.relative_to(self.root).as_posix()}:{lineno}: {line.strip()[:120]}")
                        if len(hits) >= 30:
                            return "\n".join(hits)
            except OSError:
                continue
        return "\n".join(hits) if hits else f"no matches for {query!r} under {path}"

    def command(self, argv: list[str], timeout: float = 30) -> dict:
        if not argv or not all(isinstance(a, str) and not SECRET.search(a) for a in argv):
            raise ValueError("invalid command")
        if self.stop():
            raise ValueError("kill switch active")
        if self.execution:
            if not self.execution.verified:
                raise ValueError("execution sandbox unverified")
            argv=self.execution.command(self.root,argv)
        environment = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG") if key in os.environ}
        environment.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
        output = self.root / ".brood-output"
        if output.is_symlink():
            raise ValueError("unsafe output path")
        deadline = time.monotonic() + timeout
        with output.open("wb") as stream:
            try:
                process = subprocess.Popen(argv, cwd=self.root, env=environment, stdin=subprocess.DEVNULL,
                                           stdout=stream, stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
            except FileNotFoundError:
                output.unlink(missing_ok=True)
                return {"exit_code": 127, "output": f"command not found: {argv[0]}", "stopped": False}
            stopped = False
            while process.poll() is None:
                if self.stop() or time.monotonic() >= deadline or output.stat().st_size > 1_000_000:
                    stopped = True
                    if os.name == "nt":
                        process.kill()
                    else:
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    break
                time.sleep(.02)
        text = output.read_bytes()[:12_000].decode("utf-8", errors="replace")
        output.unlink(missing_ok=True)
        return {"exit_code": process.returncode if not stopped else -1, "output": redact(text), "stopped": stopped}

    def run_tests(self, timeout=30):
        return self.command(self.test_command, timeout)

    def call(self, tool: str, args: dict, timeout=30):
        if tool == "read_file":
            return self.read_file(**args)
        if tool == "write_file":
            return self.write_file(**args)
        if tool == "edit_file":
            return self.edit_file(**args)
        if tool == "search_files":
            return self.search_files(**args)
        if tool == "run_tests":
            return self.run_tests(timeout)
        if tool in ("git_status", "git_diff"):
            return self.command(["git", "status", "--short"] if tool == "git_status" else ["git", "diff", "--no-ext-diff"], timeout)
        if tool == "shell" and self.allow_shell:
            argv = args.get("argv")
            if argv is None and isinstance(args.get("command"), str):
                import shlex
                argv = shlex.split(args["command"])
            if not isinstance(argv, list):
                return "error: shell requires args.argv as list of strings"
            return self.command(argv, timeout)
        raise ValueError("tool disabled")


class Agent:
    def __init__(self, genome: Genome, model, workspace: Workspace, ledger: Ledger, limits=None):
        self.genome, self.model, self.workspace, self.ledger = validate(genome), model, workspace, ledger
        self.limits = limits

    def run(self, issue: str, *, token_cap=20_000, max_steps=20, timeout=120, seed=0, task_id=None) -> dict:
        started = time.monotonic()
        tokens, cost = 0, 0.0
        run_id=uuid.uuid4().hex
        task_id=task_id or run_id
        tests_ran=False
        test_exit_code=None
        protocol = '\nReply as raw JSON only (no markdown fences): {"tool":"read_file","args":{"path":"file"}} or {"done":true,"lesson":"brief lesson"}. One tool per turn. Available tools: '
        protocol += ('Tool args: search_files {query,path?} (find symbol/text in *.py files, default path="src"); '
                     'read_file {path,start_line?,max_lines?} (1-based, default 80 lines, max 200); '
                     'edit_file {path,old_text,new_text} (preferred for editing existing files; old_text must match uniquely once); '
                     'write_file {path,content}; shell {argv:[strings]}; run_tests {}, git_status {}, git_diff {}. '
                     'Outputs are capped at 2000 characters; inspect large files in small ranges. Paths are relative to the task checkout. ')
        messages = [{"role": "system", "content": self.genome.prompt + "\n" + self.genome.memory + protocol + json.dumps(self.genome.tools)},
                    {"role": "user", "content": issue[:12_000]}]
        result, lesson, tests_passed = "exhausted", "", False
        try:
            if not self.model.is_fake and self.limits is None:
                raise ValueError("real model requires durable spending limits")
            for step in range(max_steps):
                if self.workspace.stop() or time.monotonic() - started >= timeout:
                    raise ValueError("killed or timed out")
                if self.limits:
                    self.limits.check()
                remaining = token_cap - tokens
                if remaining <= 0:
                    raise ValueError("task token cap")
                # Byte count is a conservative tokenizer-independent input bound.
                context_bound = len(json.dumps(messages, ensure_ascii=False).encode()) + 16*len(messages)
                if not self.model.is_fake and context_bound >= remaining:
                    raise ValueError("context exceeds remaining task budget")
                output_cap = min(2048, max(1, remaining - context_bound)) if not self.model.is_fake else min(2048, remaining)
                reservation = self.limits.reserve_spend(self.model.reserve_cost(context_bound + output_cap)) if self.limits else None
                response = self.model.complete(messages, output_cap, seed)
                used, charged = response["tokens"], response["cost_usd"]
                if type(used) is not int or used <= 0 or type(charged) not in (int, float) or not math.isfinite(charged) or charged < 0:
                    raise ValueError("invalid usage accounting")
                tokens += used
                cost += charged
                if self.limits:
                    self.limits.settle_spend(reservation, charged)
                self.ledger.log("agent_step", agent=self.genome.meta["id"], step=step, tokens=used, cost_usd=charged, fake=self.model.is_fake)
                if time.monotonic()-started>=timeout or self.workspace.stop():
                    raise ValueError("task stopped after model call")
                if tokens > token_cap:
                    raise ValueError("task token cap")
                raw = response["content"].strip()
                if "```" in raw:
                    for part in raw.split("```"):
                        s = part.strip()
                        if s.startswith("json"):
                            s = s[4:].strip()
                        if s.startswith("{") and s.endswith("}"):
                            raw = s
                            break
                if not raw.startswith("{") and "{" in raw:
                    raw = raw[raw.index("{"):raw.rindex("}") + 1]
                action = json.loads(raw)
                if not isinstance(action, dict):
                    raise ValueError("invalid model action")
                if action.get("done") is True:
                    lesson = str(action.get("lesson", ""))[:180]
                    test_exit_code=self.workspace.run_tests(max(.1, min(30, timeout - (time.monotonic()-started))))["exit_code"]
                    tests_ran=True
                    tests_passed=test_exit_code == 0
                    result = "solved" if tests_passed else "failed"
                    break
                tool = action["tool"]
                if tool not in {t["name"] for t in self.genome.tools}:
                    raise ValueError("tool outside genome")
                tool_result = self.workspace.call(tool, action.get("args", {}), max(.1, min(30, timeout - (time.monotonic()-started))))
                if tool=="run_tests":
                    test_exit_code=tool_result.get("exit_code") if isinstance(tool_result,dict) else None
                    tests_ran=type(test_exit_code) is int
                    tests_passed=tests_ran and test_exit_code==0
                elif tool in ("write_file","edit_file","shell"):
                    tests_ran,test_exit_code,tests_passed=False,None,False
                result_text = json.dumps(redact(tool_result))
                if len(result_text) > 4000:
                    result_text = result_text[:4000] + "...[truncated]"
                messages += [{"role": "assistant", "content": response["content"]}, {"role": "user", "content": result_text}]
                self.ledger.log("tool_step", agent=self.genome.meta["id"], tool=tool, step=step)
        except Exception as error:
            result = "refused"
            # Exception messages may contain provider or tool content; only log class.
            self.ledger.log("task_refused", agent=self.genome.meta["id"], reason=type(error).__name__)
        remaining_time=timeout-(time.monotonic()-started)
        if not tests_ran and not self.workspace.stop() and remaining_time>0 and (self.limits is None or not self.limits.stopped()):
            try:
                verification=self.workspace.run_tests(min(30,remaining_time))
                test_exit_code=verification.get('exit_code')
                tests_ran=type(test_exit_code) is int
                tests_passed=test_exit_code==0
                self.ledger.log('final_verification',agent=self.genome.meta['id'],task_id=task_id,exit_code=test_exit_code)
                if result=='exhausted':
                    result='solved' if tests_passed else 'failed'
            except Exception as error:
                self.ledger.log('final_verification_refused',agent=self.genome.meta['id'],reason=type(error).__name__)
        if result=='exhausted' and tests_ran:
            result='solved' if tests_passed else 'failed'
        outcome = {"result": result, "tests_passed": tests_passed, "tests_ran":tests_ran,"test_exit_code":test_exit_code,"run_id":run_id,"task_id":task_id,"lesson": redact(lesson), "tokens": tokens,
                   "cost_usd": cost, "seconds": time.monotonic() - started, "fake": self.model.is_fake}
        self.ledger.log("task_result", agent=self.genome.meta["id"], **outcome)
        return outcome
