from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .genome import load, summary, ALLOWLIST
from .ledger import Ledger
from .sprites_adapter import safe_name


def validate_summary(data: dict):
    if not isinstance(data, dict) or set(data) != {"id", "name", "generation", "tool_names", "lesson_count"}:
        raise ValueError("summary only")
    safe_name(data["id"])
    if not isinstance(data["name"], str) or not 1 <= len(data["name"]) <= 80:
        raise ValueError("name")
    if type(data["generation"]) is not int or data["generation"] < 0:
        raise ValueError("generation")
    if type(data["lesson_count"]) is not int or not 0 <= data["lesson_count"] <= 40:
        raise ValueError("lesson count")
    if not isinstance(data["tool_names"], list) or not all(isinstance(t, str) and t in ALLOWLIST for t in data["tool_names"]) or len(set(data["tool_names"])) != len(data["tool_names"]):
        raise ValueError("tool names")
    return data


def make_server(genome, ledger, *, host="0.0.0.0", port=8080, accept_peer=lambda data: True,
                task_handler=None, kill_handler=None, watch_handler=None, stopped=lambda: False, controller_mode=False):
    """Expose only summary courtship by default. Controller mode requires a private Sprite URL."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, status, body):
            raw = json.dumps(body, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/health":
                return self.respond(200, {"agent": summary(genome), "killed": stopped(), "controller_mode":controller_mode})
            self.respond(404, {"error": "unknown route"})

        def do_POST(self):
            self.connection.settimeout(5)
            if self.path not in ("/courtship", "/task", "/kill", "/watch"):
                return self.respond(404, {"error": "unknown route"})
            if self.path != "/courtship" and not controller_mode:
                return self.respond(403, {"error": "visitor cannot execute controller actions"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 4096:
                    raise ValueError("body limit")
                body = json.loads(self.rfile.read(length))
                if self.path == "/courtship":
                    validate_summary(body)
                    accept = not stopped() and body["id"] != genome.meta["id"] and accept_peer(body) is True
                    ledger.log("courtship_accepted" if accept else "courtship_refused", peer=body["id"])
                    return self.respond(200, {"accept": accept, "summary": summary(genome)})
                if self.path == "/kill" and kill_handler and body == {}:
                    kill_handler()
                    return self.respond(200, {"killed": True})
                if self.path == "/watch" and watch_handler and body=={} and not stopped():
                    return self.respond(200,watch_handler())
                if self.path == "/task" and task_handler and set(body) == {"task_id"} and isinstance(body["task_id"], str) and not stopped():
                    return self.respond(200, task_handler(body["task_id"]))
                return self.respond(403, {"error": "action refused"})
            except Exception:
                ledger.log("request_refused", route=self.path)
                self.respond(400, {"error": "invalid request"})

    return ThreadingHTTPServer((host, port), Handler)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--genome", default="genomes/parent_a")
    parser.add_argument("--ledger", default=".runtime/events.jsonl")
    parser.add_argument("--port", type=int, default=8080)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--runtime",type=Path)
    mode.add_argument("--summary",action="store_true")
    args = parser.parse_args()
    if args.runtime is None and not args.summary and Path("runtime_config.json").is_file():
        args.runtime=Path("runtime_config.json")
    if args.runtime:
        from .worker import from_config
        config=json.loads(args.runtime.read_text())
        if config.get("private_url_verified") is not True:
            raise ValueError("task endpoints require verified private Sprite URL")
        worker=from_config(args.runtime)
        make_server(worker.genome,worker.ledger,port=args.port,controller_mode=True,
                    task_handler=worker.run,kill_handler=worker.limits.kill,watch_handler=getattr(worker,"watch",None),stopped=worker.limits.stopped).serve_forever()
    else:
        make_server(load(Path(args.genome)), Ledger(Path(args.ledger)), port=args.port).serve_forever()


if __name__ == "__main__":
    main()
