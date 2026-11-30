from __future__ import annotations

import json
import math
import time
import uuid
from pathlib import Path

from .genome import SECRET
from .ledger import redact
from .limits import Refused


class QueuedWorkspace:
    """Broker-side tool queue. Only the external supervisor executes requests."""

    tools = frozenset({"read_file", "write_file", "edit_file", "search_files", "run_tests", "shell", "git_status", "git_diff"})

    def __init__(self, root: Path, *, stop=lambda: False, relay_grace=0, deadline=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.stop = lambda: stop() or (self.root / "KILL").exists()
        self.relay_grace, self.deadline = relay_grace, deadline

    def call(self, tool: str, args: dict, timeout=30):
        if tool not in self.tools or not isinstance(args, dict):
            raise Refused("unsupported tool request")
        payload = json.dumps(args)
        if len(payload.encode()) > 100_000 or SECRET.search(payload):
            raise Refused("unsafe tool request")
        if not math.isfinite(timeout) or timeout <= 0 or self.stop():
            raise Refused("tool stopped")
        identity = uuid.uuid4().hex
        request = {"id": identity, "tool": tool, "args": args, "timeout": min(timeout, 120)}
        pending = self.root / "request.pending"
        pending.write_text(json.dumps(request), encoding="utf-8")
        pending.replace(self.root / "request.json")
        deadline = time.monotonic() + timeout + self.relay_grace
        if self.deadline is not None:
            deadline = min(deadline, self.deadline)
        while time.monotonic() < deadline and not self.stop():
            response = self.root / "response.json"
            try:
                if response.stat().st_size > 100_000:
                    raise Refused("oversized tool response")
                result = json.loads(response.read_text(encoding="utf-8"))
                if isinstance(result, dict) and result.get("id") == identity:
                    if "error" in result or "result" not in result:
                        raise Refused("tool execution refused")
                    return redact(result["result"])
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            time.sleep(min(.02, max(0, deadline - time.monotonic())))
        raise Refused("tool stopped or timed out")

    def run_tests(self, timeout=30):
        return self.call("run_tests", {}, timeout)
