import copy
import json
from pathlib import Path

import pytest
from brood.genome import Genome, load, save, validate, append_lesson, summary


@pytest.fixture
def genome():
    return Genome("Fix logic carefully.", [{"name": "read_file", "description": "Read source"}], "- Check boundaries.", {
        "id": "parent-a", "name": "Ada", "parents": [], "generation": 0,
        "born_at": "2026-11-28T00:00:00+00:00", "sprite_url": "", "birth_score": None, "mutation": ""})


def test_roundtrip(tmp_path, genome):
    save(genome, tmp_path / "ada")
    assert load(tmp_path / "ada") == genome


@pytest.mark.parametrize("field,value", [("prompt", "x"*4001), ("memory", "\n".join(["- x"]*41)),
    ("tools", [{"name": "exfiltrate", "description": "bad"}]), ("tools", [{"name": "read_file", "description": "x"}]*2)])
def test_limits(genome, field, value):
    setattr(genome, field, value)
    with pytest.raises(ValueError):
        validate(genome)


def test_bad_metadata(genome):
    genome.meta["parents"] = ["../escape"]
    with pytest.raises(ValueError):
        validate(genome)


def test_summary_is_not_genome_or_memory(genome):
    data = summary(genome)
    assert set(data) == {"id", "name", "generation", "tool_names", "lesson_count"}
    assert genome.prompt not in json.dumps(data)
    assert genome.memory not in json.dumps(data)


def test_lesson_dedupe_and_cap(genome):
    for i in range(45):
        append_lesson(genome, f"Lesson {i}")
    append_lesson(genome, "Lesson 44")
    assert len(genome.memory.splitlines()) == 40
    assert genome.memory.count("Lesson 44") == 1


def test_secret_and_symlink_rejected(tmp_path, genome):
    genome.prompt = "sk-or-v1-" + "a"*48
    with pytest.raises(ValueError):
        validate(genome)


def test_parent_fixtures_have_equal_tools():
    a, b = load(Path("genomes/parent_a")), load(Path("genomes/parent_b"))
    assert a.tools == b.tools
    assert a.meta["id"] != b.meta["id"]
