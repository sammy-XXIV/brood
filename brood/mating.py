from __future__ import annotations

import json
import hashlib
from dataclasses import asdict
import math
import random
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .genome import Genome, save, summary, validate
from .limits import Refused
from .server import validate_summary

MUTATIONS = (
    "Before editing, state one assumption that could be false.",
    "Prefer a concrete boundary example before proposing a change.",
    "After fixing, inspect one neighboring configuration path.",
    "Use a shell search to locate relevant symbols before opening narrow source ranges.",
)


def fingerprint(genome) -> str:
    return hashlib.sha256(json.dumps(asdict(validate(genome)),sort_keys=True,separators=(",", ":")).encode()).hexdigest()


def courtship(a, b, peer, local_accept, demo_score, limits, ledger) -> dict:
    limits.check()
    if a.meta["id"] == b.meta["id"] or local_accept(summary(b)) is not True:
        ledger.log("courtship_refused", peer=b.meta["id"], side="local")
        raise Refused("local courtship refused")
    response = peer.courtship(summary(a))
    if not isinstance(response, dict) or set(response) != {"accept", "summary"}:
        ledger.log("courtship_refused", reason="invalid peer response")
        raise Refused("invalid peer response")
    validate_summary(response["summary"])
    if response["accept"] is not True or response["summary"] != summary(b):
        ledger.log("courtship_refused", peer=b.meta["id"], side="remote")
        raise Refused("remote courtship refused")
    # Demo executor returns independently graded scores, not model self-assessment.
    scores = {a.meta["id"]: demo_score(b, a), b.meta["id"]: demo_score(a, b)}
    if any(type(s) not in (int, float) or not math.isfinite(s) or not 0 <= s <= 1 for s in scores.values()):
        ledger.log("courtship_refused", reason="invalid demo scores")
        raise Refused("unverified demo scores")
    limits.check()
    ledger.log("courtship_completed", parents=[a.meta["id"], b.meta["id"]], scores=scores)
    identifier=limits.authorize_courtship([fingerprint(a),fingerprint(b)])
    return {"id":identifier,"scores":scores}


def mate(a, b, model, children: Path, ledger, limits, *, seed=0, token_cap=8000, courtship_id=None) -> Genome:
    validate(a), validate(b)
    limits.check()
    limits.consume_courtship(courtship_id,[fingerprint(a),fingerprint(b)])
    if a.meta["id"] == b.meta["id"]:
        raise Refused("distinct parents required")
    request = {"parents": [{"prompt": p.prompt, "tools": p.tools, "memory": p.memory} for p in (a, b)]}
    messages = [{"role": "system", "content": 'Blend the two coding-agent prompts. Return JSON with prompt, tools and memory only. Merge tools and deduplicate lessons. Do not introduce a mutation; the controller applies exactly one.'},
                {"role": "user", "content": json.dumps(request)}]
    context_bound = len(json.dumps(messages).encode()) + 32
    if not model.is_fake and context_bound >= token_cap:
        raise Refused("crossover context exceeds budget")
    output_cap = min(2000, token_cap - context_bound) if not model.is_fake else min(2000, token_cap)
    reservation = limits.reserve_spend(model.reserve_cost(context_bound + output_cap))
    reply = model.complete(messages, output_cap, seed)
    limits.settle_spend(reservation, reply["cost_usd"])
    if type(reply["tokens"]) is not int or not 0 < reply["tokens"] <= token_cap:
        raise Refused("crossover token cap")
    raw = reply["content"].strip()
    if "```" in raw:
        for part in raw.split("```"):
            s = part.strip()
            if s.startswith("json"):
                s = s[4:].strip()
            if s.startswith("{") and s.endswith("}"):
                raw = s
                break
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {"prompt", "tools", "memory"}:
        raise Refused("invalid crossover schema")
    # The union and inherited memories are deterministic guardrails on model output.
    tools = {tool["name"]: tool for parent in (a, b) for tool in parent.tools}
    if not isinstance(data["tools"], list) or {t["name"] for t in data["tools"]} != set(tools):
        raise Refused("crossover changed tool capabilities")
    mutation = random.Random(seed).choice(MUTATIONS)
    memories = list(dict.fromkeys(a.memory.splitlines() + b.memory.splitlines()))[-40:]
    child = Genome(data["prompt"] + "\n" + mutation, list(tools.values()), "\n".join(memories), {
        "id": "brood-child-" + uuid.uuid4().hex[:12], "name": "Broodling", "parents": [a.meta["id"], b.meta["id"]],
        "generation": max(a.meta["generation"], b.meta["generation"]) + 1,
        "born_at": datetime.now(timezone.utc).isoformat(), "sprite_url": "", "birth_score": None, "mutation": mutation})
    validate(child)
    save(child, Path(children) / child.meta["id"])
    ledger.log("crossover_completed", child=child.meta["id"], parents=child.meta["parents"], mutation=mutation,
               tokens=reply["tokens"], cost_usd=reply["cost_usd"], fake=model.is_fake)
    return child
