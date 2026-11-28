from __future__ import annotations

import math
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .ledger import Ledger
from .sprites_adapter import safe_name


class Refused(RuntimeError):
    pass


class Limits:
    """Durable controller state; never store this directory in a worker checkpoint."""

    def __init__(self, root: Path, ledger: Ledger, *, population_cap=8, births_per_hour=3, spend_cap=5.0):
        if type(population_cap) is not int or population_cap < 1 or type(births_per_hour) is not int or births_per_hour < 1 or not math.isfinite(spend_cap) or spend_cap < 0:
            raise ValueError("invalid limits")
        self.root, self.ledger = Path(root), ledger
        self.root.mkdir(parents=True, exist_ok=True)
        self.population_cap, self.births_per_hour, self.spend_cap = population_cap, births_per_hour, spend_cap
        self.database = self.root / "limits.sqlite"
        self.kill_file = self.root / "KILL"
        with self._transaction() as connection:
            connection.execute("CREATE TABLE IF NOT EXISTS agents (id TEXT PRIMARY KEY, state TEXT NOT NULL, born REAL NOT NULL)")
            connection.execute("CREATE TABLE IF NOT EXISTS spend (id TEXT PRIMARY KEY, amount REAL NOT NULL, settled INTEGER NOT NULL)")
            connection.execute("CREATE TABLE IF NOT EXISTS flags (name TEXT PRIMARY KEY)")
            connection.execute("CREATE TABLE IF NOT EXISTS courtships (id TEXT PRIMARY KEY, fingerprints TEXT NOT NULL, at REAL NOT NULL, used INTEGER NOT NULL)")
            connection.execute("CREATE TABLE IF NOT EXISTS worker_leases (id TEXT PRIMARY KEY)")
            connection.execute("CREATE TABLE IF NOT EXISTS resource_leases (resource TEXT PRIMARY KEY, owner TEXT NOT NULL)")

    @contextmanager
    def resource_lease(self, resource: str):
        safe_name(resource)
        owner = uuid.uuid4().hex
        with self._transaction() as connection:
            self._check(connection)
            if connection.execute("SELECT 1 FROM resource_leases WHERE resource=?", (resource,)).fetchone():
                self._refuse("execution Sprite is busy")
            connection.execute("INSERT INTO resource_leases VALUES (?,?)", (resource, owner))
        try:
            yield
        finally:
            with self._transaction() as connection:
                connection.execute("DELETE FROM resource_leases WHERE resource=? AND owner=?", (resource, owner))

    @contextmanager
    def _transaction(self):
        connection = sqlite3.connect(self.database, timeout=10)
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _refuse(self, reason: str):
        self.ledger.log("limit_refused", reason=reason)
        raise Refused(reason)

    def _check(self, connection):
        if self.kill_file.exists() or connection.execute("SELECT 1 FROM flags WHERE name='kill'").fetchone():
            self._refuse("kill switch active")

    def check(self):
        with self._transaction() as connection:
            self._check(connection)

    def stopped(self) -> bool:
        try:
            self.check()
            return False
        except (Refused, sqlite3.Error):
            return True

    def kill(self):
        self.kill_file.write_text("killed\n")
        with self._transaction() as connection:
            connection.execute("INSERT OR IGNORE INTO flags VALUES ('kill')")
        self.ledger.log("kill_activated")

    def register(self, agent_id: str):
        safe_name(agent_id)
        with self._transaction() as connection:
            self._check(connection)
            existing = connection.execute("SELECT state FROM agents WHERE id=?", (agent_id,)).fetchone()
            if existing:
                if existing[0] != "active":
                    self._refuse("agent is not active")
                return
            count = connection.execute("SELECT COUNT(*) FROM agents WHERE state IN ('active','pending')").fetchone()[0]
            if count >= self.population_cap:
                self._refuse("population cap")
            connection.execute("INSERT INTO agents VALUES (?, 'active', 0)", (agent_id,))

    def reserve_birth(self, child_id: str):
        safe_name(child_id)
        with self._transaction() as connection:
            self._check(connection)
            if connection.execute("SELECT 1 FROM agents WHERE id=?", (child_id,)).fetchone():
                self._refuse("duplicate child")
            count = connection.execute("SELECT COUNT(*) FROM agents WHERE state IN ('active','pending')").fetchone()[0]
            if count >= self.population_cap:
                self._refuse("population cap")
            recent = connection.execute("SELECT COUNT(*) FROM agents WHERE born>?", (time.time()-3600,)).fetchone()[0]
            if recent >= self.births_per_hour:
                self._refuse("birth rate cap")
            connection.execute("INSERT INTO agents VALUES (?, 'pending', ?)", (child_id, time.time()))
        self.ledger.log("birth_reserved", child=child_id)

    def finish_birth(self, child_id: str, passed: bool):
        with self._transaction() as connection:
            if passed:
                self._check(connection)
            changed = connection.execute("UPDATE agents SET state=? WHERE id=? AND state='pending'", ("active" if passed else "failed", child_id)).rowcount
            if changed != 1:
                self._refuse("birth not pending")

    def is_active(self, agent_id: str) -> bool:
        with self._transaction() as connection:
            self._check(connection)
            return connection.execute("SELECT 1 FROM agents WHERE id=? AND state='active'", (agent_id,)).fetchone() is not None

    def authorize_courtship(self, fingerprints: list[str]) -> str:
        import json
        identifier=uuid.uuid4().hex
        with self._transaction() as connection:
            self._check(connection)
            connection.execute("INSERT INTO courtships VALUES (?,?,?,0)",(identifier,json.dumps(fingerprints),time.time()))
        return identifier

    def consume_courtship(self, identifier: str, fingerprints: list[str]):
        import json
        with self._transaction() as connection:
            self._check(connection)
            row=connection.execute("SELECT fingerprints,at,used FROM courtships WHERE id=?",(identifier,)).fetchone()
            if not row or row[2] or row[0]!=json.dumps(fingerprints) or time.time()-row[1]>1800:
                self._refuse("courtship missing, stale, reused or genome changed")
            connection.execute("UPDATE courtships SET used=1 WHERE id=?",(identifier,))

    def reserve_spend(self, amount: float) -> str:
        if type(amount) not in (int, float) or not math.isfinite(amount) or amount < 0:
            self._refuse("invalid spend reservation")
        identifier = uuid.uuid4().hex
        with self._transaction() as connection:
            self._check(connection)
            total = connection.execute("SELECT COALESCE(SUM(amount),0) FROM spend").fetchone()[0]
            if total + amount > self.spend_cap + 1e-10:
                self._refuse("spend cap")
            connection.execute("INSERT INTO spend VALUES (?, ?, 0)", (identifier, amount))
        return identifier

    def allocate_worker(self,amount: float) -> dict:
        # Retain the entire reservation, including unknown/unused spend, across restores.
        identifier=self.reserve_spend(amount)
        self.ledger.log("worker_budget_allocated",reservation=identifier,ceiling_usd=amount)
        return {"id":identifier,"ceiling_usd":amount}

    def accounted_spend(self) -> float:
        with self._transaction() as connection:
            return connection.execute("SELECT COALESCE(SUM(amount),0) FROM spend").fetchone()[0]

    def replace_stopped_resource(self, previous: str, replacement: str):
        """Operator repair reservation for execution/judge VMs; keeps the kill active."""
        safe_name(previous); safe_name(replacement)
        prefix=next((p for p in ("brood-execution","brood-judge") if previous==p or previous.startswith(p+"-")),None)
        if prefix is None or not replacement.startswith(prefix+"-"):
            self._refuse("only disposable infrastructure can be replaced")
        with self._transaction() as connection:
            killed=self.kill_file.exists() or connection.execute("SELECT 1 FROM flags WHERE name='kill'").fetchone()
            if not killed:
                self._refuse("infrastructure repair requires stopped family")
            old=connection.execute("SELECT state FROM agents WHERE id=?",(previous,)).fetchone()
            if old!=("active",) or connection.execute("SELECT 1 FROM agents WHERE id=?",(replacement,)).fetchone():
                self._refuse("unknown resource or duplicate replacement")
            connection.execute("UPDATE agents SET state='retired' WHERE id=?",(previous,))
            connection.execute("INSERT INTO agents VALUES (?, 'active', 0)",(replacement,))
        self.ledger.log("infrastructure_replacement_reserved",previous=previous,replacement=replacement,family_still_killed=True)

    def resume_after_repair(self, resources: list[str], verify):
        """Operator-only recovery after this controller's infrastructure failure."""
        if not resources or any(not isinstance(name,str) for name in resources):
            self._refuse("verified repair resources required")
        def stamp():
            return self.kill_file.stat().st_mtime_ns if self.kill_file.exists() else None
        with self._transaction() as connection:
            if not self.kill_file.exists() and not connection.execute("SELECT 1 FROM flags WHERE name='kill'").fetchone():
                self._refuse("family is not stopped")
            for name in resources:
                if connection.execute("SELECT state FROM agents WHERE id=?",(name,)).fetchone()!=("active",):
                    self._refuse("repair resource is not reserved")
            original=stamp()
        if verify() is not True:
            self._refuse("live repair verification failed")
        with self._transaction() as connection:
            if stamp()!=original:
                self._refuse("kill flag changed during recovery")
            for name in resources:
                if connection.execute("SELECT state FROM agents WHERE id=?",(name,)).fetchone()!=("active",):
                    self._refuse("repair reservation changed")
            self.kill_file.unlink(missing_ok=True)
            connection.execute("DELETE FROM flags WHERE name='kill'")
        self.ledger.log("operator_recovery_completed",resources=resources,budget_preserved=True)

    def claim_worker_lease(self,identifier: str):
        if not isinstance(identifier,str) or len(identifier)!=32:
            self._refuse("invalid worker budget allocation")
        with self._transaction() as connection:
            self._check(connection)
            if connection.execute("SELECT 1 FROM worker_leases WHERE id=?",(identifier,)).fetchone():
                self._refuse("worker budget allocation already used")
            connection.execute("INSERT INTO worker_leases VALUES (?)",(identifier,))

    def settle_spend(self, identifier: str, actual: float):
        if type(actual) not in (int, float) or not math.isfinite(actual) or actual < 0:
            self._refuse("invalid charged amount")
        overrun = False
        with self._transaction() as connection:
            row = connection.execute("SELECT amount,settled FROM spend WHERE id=?", (identifier,)).fetchone()
            if not row or row[1]:
                self._refuse("unknown or settled reservation")
            overrun = actual > row[0] + 1e-10
            connection.execute("UPDATE spend SET amount=?, settled=1 WHERE id=?", (actual, identifier))
            if overrun:
                connection.execute("INSERT OR IGNORE INTO flags VALUES ('kill')")
        self.ledger.log("spend_settled", cost_usd=actual)
        if overrun:
            self.kill_file.write_text("pricing overrun\n")
            self._refuse("model exceeded pricing bound; killed")
