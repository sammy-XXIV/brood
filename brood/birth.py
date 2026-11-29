from __future__ import annotations

import math
import shutil
from typing import Callable
from pathlib import Path

from .genome import save, validate
from .limits import Refused


class BirthFailed(Refused):
    pass


def valid_score(score):
    return type(score) in (int, float) and math.isfinite(score) and 0 <= score <= 1


def valid_parent_scores(scores):
    return (isinstance(scores,dict) and set(scores)=={'A','B'}
            and all(isinstance(pair,list) and len(pair)==2 and all(valid_score(s) for s in pair) for pair in scores.values()))


def birth(child, children: Path, parent_sprite: str, sprites, limits, ledger, parent_scores: dict | Callable[[],dict], evaluate, before_rollback: Callable[[],None] | None = None):
    """Controller-supplied evaluator must grade the entire dev set on isolated workers."""
    validate(child)
    identifier = child.meta["id"]
    child_dir = Path(children).resolve() / identifier
    if not child_dir.is_relative_to(Path(children).resolve()) or child_dir.is_symlink():
        raise BirthFailed("unsafe child genome path")
    deferred=parent_scores if callable(parent_scores) else None
    if deferred is None and not valid_parent_scores(parent_scores):
        ledger.log("birth_refused", child=identifier, reason="missing parent specialty scores")
        raise BirthFailed("verified scores for both parents on both specialties required")
    limits.reserve_birth(identifier)
    checkpoint, spawned = None, False
    try:
        with limits.resource_lease(parent_sprite):
            checkpoint = sprites.checkpoint(parent_sprite)
            ledger.log("checkpoint_created", sprite=parent_sprite, checkpoint=checkpoint)
            workspace = sprites.create_from_checkpoint(parent_sprite, checkpoint, identifier)
            spawned = True
        save(child, child_dir)
        sprites.prepare_child(child,activate=False)
        ledger.log("birth_started", child=identifier, checkpoint=checkpoint)
        scores = evaluate(child, workspace)
        if not isinstance(scores, dict) or set(scores) != {"A", "B"} or not all(valid_score(s) for s in scores.values()):
            raise BirthFailed("invalid or incomplete dev scores")
        if deferred is not None:
            parent_scores=deferred()
        if not valid_parent_scores(parent_scores):
            raise BirthFailed('verified parent scores unavailable; child remains unapproved')
        if any(scores[kind] < min(parent_scores[kind]) for kind in ("A", "B")):
            raise BirthFailed("child below weaker parent specialty score")
        limits.check()
        child.meta["birth_score"] = sum(scores.values()) / 2
        if isinstance(workspace, dict):
            child.meta["sprite_url"] = workspace["url"]
        save(child, child_dir)
        sprites.prepare_child(child,activate=True)
        limits.finish_birth(identifier, True)
        ledger.log("birth_passed", child=identifier, scores=scores, checkpoint=checkpoint, fake=sprites.is_fake)
        return child
    except Exception as error:
        cleanup_ok = True
        if before_rollback is not None:
            try:
                before_rollback()  # stop/wait scorers and release their leases first
            except Exception:
                cleanup_ok = False
        if checkpoint is not None and cleanup_ok:
            try:
                with limits.resource_lease(parent_sprite):
                    sprites.restore(parent_sprite, checkpoint)
                ledger.log("checkpoint_restored", sprite=parent_sprite, checkpoint=checkpoint)
            except Exception:
                cleanup_ok = False
        if spawned:
            try:
                sprites.destroy(identifier)
            except Exception:
                cleanup_ok = False
        if child_dir.exists():
            try:
                shutil.rmtree(child_dir)
            except OSError:
                cleanup_ok=False
        try:
            limits.finish_birth(identifier, False)
        except Exception:
            cleanup_ok=False
        ledger.log("birth_failed", child=identifier, reason=type(error).__name__, rollback_complete=cleanup_ok, fake=sprites.is_fake)
        if not cleanup_ok:
            limits.kill()
        raise BirthFailed("birth failed; child cannot serve") from None
