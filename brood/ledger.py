from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from .genome import SECRET

SENSITIVE = re.compile(r"(?:authorization|api.?key|password|secret|access.?token)", re.I)


def redact(value):
    if isinstance(value, dict):
        return {str(key): "[redacted]" if SENSITIVE.search(str(key)) else redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return SECRET.sub("[redacted]", value)[:2000]
    return value


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def log(self, event: str, **fields):
        entry = redact({"at": datetime.now(timezone.utc).isoformat(), "event": event, **fields})
        data = (json.dumps(entry, allow_nan=False, separators=(",", ":")) + "\n").encode()
        with self.lock:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(descriptor, data)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        return entry

    def read(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line]
