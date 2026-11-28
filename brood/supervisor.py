from __future__ import annotations

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

from .bridge import QueuedWorkspace
from .limits import Refused
from .sprites_adapter import AdapterError


class Supervisor:
    """Operator-side relay. Agent code and all generated commands run on Sprites."""

    def __init__(self, cli, broker: str, worker: str, limits, ledger):
        self.cli, self.broker, self.worker = cli, broker, worker
        self.limits, self.ledger = limits, ledger

    def attempt(self, config: dict, *, checkpoint: str, candidate: str, test_command: list[str]):
        self.limits.check()
        birth_dev = config.get("purpose") == "birth" and config.get("task_id") in config.get("registered_dev_ids", [])
        if not self.limits.is_active(self.broker) and not birth_dev:
            raise Refused("broker has not passed birth gate")
        with self.limits.resource_lease(self.broker),self.limits.resource_lease(self.worker):
            return self._attempt(config, checkpoint=checkpoint, candidate=candidate, test_command=test_command)

    def _attempt(self, config: dict, *, checkpoint: str, candidate: str, test_command: list[str]):
        keep={checkpoint}
        if config.get("clean_base_checkpoint"):
            keep.add(config["clean_base_checkpoint"])
        # Restore the execution VM, including process state, before every attempt.
        self.cli.restore(self.worker, checkpoint)
        self.cli.prune_checkpoints(self.worker, keep)
        self.cli.deny_network(self.worker)
        session = uuid.uuid4().hex
        lease = self.limits.allocate_worker(config["token_cap"] * config["rate"] / 1_000_000)
        relative = ".runtime/bridge/" + session
        config = {**config, "lease_id": lease["id"], "ceiling_usd": lease["ceiling_usd"],
                  "queue": "/home/sprite/brood/" + relative}
        self.cli.install_files(self.broker, {relative + "/config.json": json.dumps(config)})
        command = ["python3", "-c", "import os,runpy,sys; os.chdir('/home/sprite/brood'); sys.argv=['brood.remote_run','" + relative + "/config.json']; runpy.run_module('brood.remote_run',run_name='__main__')"]
        executor = ThreadPoolExecutor(max_workers=2)
        if config.get("transport")=="https":
            future = executor.submit(self.cli.private_post,self.broker,"/task",{"task_id":session},timeout=config["timeout"]+75)
        else:
            future = executor.submit(self.cli.exec, self.broker, command, timeout=config["timeout"] + 75)
        seen = set()
        tool_future = None
        deadline = time.monotonic() + config["timeout"] + 30
        try:
            while not future.done():
                if self.limits.stopped() or time.monotonic() >= deadline:
                    self.cli.bridge_reply(self.broker, relative + "/KILL", "stop\n")
                    self.cli.restore(self.worker, checkpoint)
                    self.cli.prune_checkpoints(self.worker, keep)
                    raise Refused("task stopped; unconfirmed spend retained")
                try:
                    request = self.cli.bridge_request(self.broker, relative + "/request.json")
                except (AdapterError, json.JSONDecodeError):
                    time.sleep(.2)
                    continue
                if request is None:
                    time.sleep(.2)
                    continue
                if not isinstance(request, dict) or request.get("tool") not in QueuedWorkspace.tools:
                    raise Refused("invalid tool request")
                identity = request.get("id")
                if not isinstance(identity, str) or len(identity) != 32:
                    raise Refused("invalid request identity")
                if identity in seen:
                    time.sleep(.1)
                    continue
                seen.add(identity)
                timeout = request.get("timeout")
                if type(timeout) not in (int, float) or not 0 < timeout <= 120:
                    raise Refused("invalid tool timeout")
                tool_future = executor.submit(self.cli.execute_tool, self.worker, candidate, test_command, request)
                while not tool_future.done():
                    if self.limits.stopped() or time.monotonic() >= deadline:
                        raise Refused("task stopped during tool execution")
                    time.sleep(.02)
                self.limits.check()
                response = tool_future.result()
                self.cli.bridge_reply(self.broker, relative + "/response.json", json.dumps(response))
                self.ledger.log("remote_tool", tool=request["tool"], task_id=config["task_id"])
            response = future.result()
            outcome = response if isinstance(response,dict) else json.loads(response)
            self.limits.check()
            if (outcome.get("task_id") != config["task_id"] or outcome.get("fake") is not False
                    or outcome.get("agent") != config["agent_id"]):
                raise Refused("invalid remote outcome")
            self.limits.settle_spend(lease["id"], outcome["accounted_cost_usd"])
            self.ledger.log("remote_result", broker=self.broker, **outcome)
            self.ledger.log("task_result", **outcome)
            outcome["candidate_files"] = self.cli.artifact(self.worker, candidate)
            self.limits.check()
            return outcome
        finally:
            try:
                if not future.done():
                    self.cli.bridge_reply(self.broker, relative + "/KILL", "stop\n")
            finally:
                try:
                    if tool_future is not None and not tool_future.done():
                        # Interrupt an executing command first, then wait for any delayed
                        # upload/start RPC to finish before the final process reset.
                        self.cli.restore(self.worker, checkpoint)
                        try:
                            tool_future.result(timeout=180)
                        except FutureTimeout:
                            self.limits.kill()
                            self.cli.destroy(self.worker)
                            raise Refused("unconfirmed execution terminated by deleting worker") from None
                        except Exception:
                            pass
                    self.cli.restore(self.worker, checkpoint)
                    self.cli.prune_checkpoints(self.worker, keep)
                except Exception as error:
                    self.ledger.log("execution_cleanup_failed",worker=self.worker,reason=str(error) if isinstance(error,AdapterError) else type(error).__name__)
                    self.limits.kill()
                    raise Refused("execution cleanup failed; family killed") from None
                finally:
                    executor.shutdown(wait=False, cancel_futures=True)
