from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .sprites_adapter import safe_name

ALLOWLIST = frozenset({"shell", "read_file", "write_file", "edit_file", "search_files", "run_tests", "git_status", "git_diff"})
SECRET = re.compile(r"(?:sk-(?:or-v1-)?[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|AKIA[A-Z0-9]{16})")


@dataclass
class Genome:
    prompt: str
    tools: list[dict]
    memory: str
    meta: dict


def validate(genome: Genome) -> Genome:
    if not isinstance(genome.prompt, str) or not 1 <= len(genome.prompt) <= 4000:
        raise ValueError("prompt must contain 1..4000 characters")
    if not isinstance(genome.memory, str) or len(genome.memory.splitlines()) > 40 or len(genome.memory) > 8000:
        raise ValueError("memory exceeds 40 lines/8000 characters")
    if not isinstance(genome.tools, list) or len(genome.tools) > len(ALLOWLIST):
        raise ValueError("invalid tools")
    names = set()
    for tool in genome.tools:
        if (not isinstance(tool, dict) or set(tool) != {"name", "description"}
                or tool["name"] not in ALLOWLIST or tool["name"] in names
                or not isinstance(tool["description"], str) or not 1 <= len(tool["description"]) <= 200):
            raise ValueError("tool outside allowlist, duplicate or invalid description")
        names.add(tool["name"])
    meta = genome.meta
    fields = {"id", "name", "parents", "generation", "born_at", "sprite_url", "birth_score", "mutation"}
    if not isinstance(meta, dict) or set(meta) != fields:
        raise ValueError("metadata schema mismatch")
    safe_name(meta["id"])
    if not isinstance(meta["name"], str) or not 1 <= len(meta["name"]) <= 80:
        raise ValueError("invalid name")
    if not isinstance(meta["parents"], list) or len(meta["parents"]) not in (0, 2) or len(set(meta["parents"])) != len(meta["parents"]):
        raise ValueError("zero or two distinct parents required")
    for parent in meta["parents"]:
        safe_name(parent)
    if type(meta["generation"]) is not int or meta["generation"] < 0 or bool(meta["parents"]) != (meta["generation"] > 0):
        raise ValueError("invalid generation")
    if datetime.fromisoformat(meta["born_at"].replace("Z", "+00:00")).tzinfo is None:
        raise ValueError("timestamp must have timezone")
    if not isinstance(meta["sprite_url"], str) or (meta["sprite_url"] and not re.fullmatch(r"https://[a-z0-9.-]+(?:/)?", meta["sprite_url"])):
        raise ValueError("invalid Sprite URL")
    score = meta["birth_score"]
    if score is not None and (type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1):
        raise ValueError("birth score must be in [0,1]")
    if not isinstance(meta["mutation"], str) or len(meta["mutation"]) > 300:
        raise ValueError("invalid mutation")
    if SECRET.search(json.dumps([genome.prompt, genome.memory, genome.tools, genome.meta])):
        raise ValueError("credential pattern refused")
    return genome


def load(folder: Path) -> Genome:
    folder = Path(folder)
    values = {}
    for filename, limit in {"prompt.md": 16000, "memory.md": 32000, "tools.json": 8000, "meta.json": 5000}.items():
        path = folder / filename
        if path.is_symlink() or path.stat().st_size > limit:
            raise ValueError("genome file unsafe or oversized")
        text = path.read_text(encoding="utf-8")
        values[filename] = json.loads(text) if filename.endswith(".json") else text
    return validate(Genome(values["prompt.md"], values["tools.json"], values["memory.md"], values["meta.json"]))


def save(genome: Genome, folder: Path):
    validate(genome)
    folder = Path(folder)
    if folder.is_symlink():
        raise ValueError("symlink genome folder")
    folder.mkdir(parents=True, exist_ok=True)
    for name, value in {"prompt.md": genome.prompt, "memory.md": genome.memory, "tools.json": genome.tools, "meta.json": genome.meta}.items():
        target = folder / name
        if target.is_symlink():
            raise ValueError("symlink genome file")
        target.write_text(value if isinstance(value, str) else json.dumps(value, indent=2) + "\n", encoding="utf-8")


def summary(genome: Genome) -> dict:
    validate(genome)
    return {"id": genome.meta["id"], "name": genome.meta["name"], "generation": genome.meta["generation"],
            "tool_names": [t["name"] for t in genome.tools], "lesson_count": len(genome.memory.splitlines())}


def append_lesson(genome: Genome, lesson: str):
    line = "- " + " ".join(lesson.split()).removeprefix("- ")[:180]
    if SECRET.search(line):
        raise ValueError("credential in lesson")
    lines = list(dict.fromkeys([*genome.memory.splitlines(), line]))
    genome.memory = "\n".join(lines[-40:])
    validate(genome)
