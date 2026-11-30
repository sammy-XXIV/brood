"""Local 5-contestant BROOD inheritance vs. prompting benchmark on the frozen Click corpus.

Reads OPENROUTER_API_KEY from the environment only; never writes keys to disk or logs.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from pathlib import Path

from bench.grade import Grader, snapshot, suite_mark_expression
from bench.prepare import baseline as make_baseline, control as make_control
from brood.agent import Agent, Workspace
from brood.genome import Genome, append_lesson, load, save, validate
from brood.ledger import Ledger
from brood.limits import Limits
from brood.llm import OpenRouter
from brood.mating import fingerprint, mate

MODEL = "openai/gpt-4.1-mini"
RATE = 4.0  # conservative USD / 1M tokens cap for Limits accounting
TOKEN_CAP = 120_000
MAX_STEPS = 20
TIMEOUT = 120

TOOLS = [
    {"name": "search_files", "description": "Search *.py files for an exact substring (default path='src')"},
    {"name": "read_file", "description": "Read a workspace file range"},
    {"name": "edit_file", "description": "Replace a unique exact substring in a workspace file"},
    {"name": "write_file", "description": "Write a workspace file"},
    {"name": "run_tests", "description": "Run the controller-selected test command"},
    {"name": "git_status", "description": "Inspect working changes"},
    {"name": "git_diff", "description": "Inspect working diff"},
    {"name": "shell", "description": "Run a bounded command inside the workspace"},
]


class DirectOpenRouterGateway:
    """Minimal Gateway-compatible client using LLM_API_KEY / OPENROUTER_API_KEY from env."""

    def __init__(self, api_key: str, base_url: str = "https://openrouter.ai/api"):
        if not api_key:
            raise ValueError("API key environment variable required")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")

    def request(self, method: str, path: str, payload: dict | None = None) -> dict:
        url = self._base_url + path
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            url,
            data=body,
            method=method,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://github.com/sammy-XXIV/brood",
                "X-Title": "BROOD Inheritance Benchmark",
            },
        )
        last_err = None
        for attempt in range(5):
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    usage = data.get("usage", {})
                    if "cost" not in usage:
                        pt = usage.get("prompt_tokens", 0)
                        ct = usage.get("completion_tokens", 0)
                        usage["cost"] = (pt * 0.40 + ct * 1.60) / 1_000_000
                    return data
            except urllib.error.HTTPError as exc:
                last_err = f"HTTP {exc.code}"
                if exc.code in (401, 402, 403):
                    print(f"  [OpenRouter ERROR] {last_err}", flush=True)
                    break
                time.sleep(2.0 * (attempt + 1))
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_err = type(exc).__name__
                time.sleep(2.0 * (attempt + 1))
        print(f"  [OpenRouter FAILED] {last_err}", flush=True)
        raise RuntimeError(f"OpenRouter request failed: {last_err}")


def run_single_task(
    genome: Genome,
    task: dict,
    task_root: Path,
    model: OpenRouter,
    ledger: Ledger,
    limits: Limits,
    grader: Grader,
    *,
    seed: int = 0,
) -> dict:
    src = task_root / task["id"] / "source"
    files = snapshot(src)
    expression = suite_mark_expression(files)
    test_args = ["-q", "-o", "addopts="] + (["-m", expression] if expression is not None else [])
    bootstrap = (
        "import os,sys,pytest; p=os.getcwd(); sys.path[:0]=[p+'/src',p]; "
        "os.environ['PYTHONPATH']=p+'/src'+os.pathsep+p; "
        f"raise SystemExit(pytest.main({test_args!r}))"
    )
    test_cmd = [sys.executable, "-I", "-c", bootstrap]

    with tempfile.TemporaryDirectory(prefix=f"brood-run-{task['id']}-") as tmp:
        work = Path(tmp) / "repo"
        shutil.copytree(src, work)
        ws = Workspace(work, test_cmd, allow_shell=True)
        agent = Agent(genome, model, ws, ledger, limits)
        outcome = agent.run(
            task["issue"],
            token_cap=TOKEN_CAP,
            max_steps=MAX_STEPS,
            timeout=TIMEOUT,
            seed=seed,
            task_id=task["id"],
        )
        grade = grader.grade(work)
        return {
            "task_id": task["id"],
            "kind": task["kind"],
            "split": task["split"],
            "seed": seed,
            "passed": bool(grade["passed"]),
            "reason": grade.get("reason", ""),
            "diff_bytes": int(grade.get("diff_bytes", 0)),
            "result": outcome["result"],
            "tokens": int(outcome["tokens"]),
            "seconds": round(float(outcome["seconds"]), 2),
            "cost_usd": round(float(outcome["cost_usd"]), 6),
            "lesson": outcome.get("lesson", ""),
        }


def build_graders(tasks: list[dict], task_root: Path, workers: int = 2) -> dict[str, Grader]:
    graders: dict[str, Grader] = {}
    with ThreadPoolExecutor(max_workers=min(2, workers)) as ex:
        futs = {
            ex.submit(Grader, task_root / t["id"] / "source", t["targets"], timeout=120): t["id"]
            for t in tasks
        }
        for fut in as_completed(futs):
            tid = futs[fut]
            try:
                graders[tid] = fut.result()
            except ValueError as exc:
                print(f"  [SKIP on Windows] {tid}: {exc}", flush=True)
    return graders


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sanity", action="store_true", help="Run 1 dev task sanity test only")
    parser.add_argument("--model", default=MODEL, help="Model id")
    parser.add_argument("--base-url", default="https://openrouter.ai/api", help="API base URL")
    parser.add_argument("--seeds", type=int, default=3, help="Seeds per held-out task (default 3)")
    parser.add_argument("--workers", type=int, default=4, help="Parallel workers (default 4)")
    parser.add_argument("--spend-cap", type=float, default=5.0, help="Hard USD spend cap")
    args = parser.parse_args()

    api_key = (os.environ.get("LLM_API_KEY") or os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if not api_key:
        raise SystemExit("Set LLM_API_KEY or OPENROUTER_API_KEY in environment before running.")

    root = Path(__file__).resolve().parent.parent
    task_root = root / ".runtime/final_candidates"
    manifest = json.loads((task_root / "manifest.json").read_text(encoding="utf-8"))
    dev_tasks = [t for t in manifest if t["split"] == "dev"]
    heldout_tasks = [t for t in manifest if t["split"] == "heldout"]

    run_dir = root / ".runtime/local_bench_orbio"
    run_dir.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(run_dir / "events.jsonl")
    limits = Limits(run_dir / "control", ledger, spend_cap=args.spend_cap)
    gateway = DirectOpenRouterGateway(api_key, base_url=args.base_url)
    model = OpenRouter(gateway, args.model, RATE)

    # Load parents with equalized toolset (including edit_file)
    parent_a = load(root / "genomes/parent_a")
    parent_b = load(root / "genomes/parent_b")
    parent_a.tools = deepcopy(TOOLS)
    parent_b.tools = deepcopy(TOOLS)
    validate(parent_a)
    validate(parent_b)

    if args.sanity:
        t = dev_tasks[0]
        print(f"[SANITY] Grading baseline for {t['id']}...", flush=True)
        g = Grader(task_root / t["id"] / "source", t["targets"], timeout=60)
        res = run_single_task(parent_a, t, task_root, model, ledger, limits, g, seed=0)
        print(json.dumps(res, indent=2), flush=True)
        return

    # Phase 1: Distill parent experience on dev tasks (A on Type A, B on Type B)
    dev_a = [t for t in dev_tasks if t["kind"] == "A"]
    dev_b = [t for t in dev_tasks if t["kind"] == "B"]
    print(f"[PHASE 1] Building graders for {len(dev_a)} Type-A + {len(dev_b)} Type-B dev tasks...", flush=True)
    dev_graders = build_graders(dev_a + dev_b, task_root, workers=args.workers)

    dev_logs = {"Parent A": [], "Parent B": []}
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = []
        for t in dev_a:
            if t["id"] in dev_graders:
                futs.append(("Parent A", ex.submit(run_single_task, deepcopy(parent_a), t, task_root, model, ledger, limits, dev_graders[t["id"]], seed=0)))
        for t in dev_b:
            if t["id"] in dev_graders:
                futs.append(("Parent B", ex.submit(run_single_task, deepcopy(parent_b), t, task_root, model, ledger, limits, dev_graders[t["id"]], seed=0)))
        for who, fut in futs:
            r = fut.result()
            dev_logs[who].append(r)
            print(f"  [DEV {who}] {r['task_id']} passed={r['passed']} diff={r['diff_bytes']}B tok={r['tokens']} ${r['cost_usd']:.4f}", flush=True)

    # Append distilled execution lessons to each parent's genome memory
    for r in dev_logs["Parent A"]:
        if r["lesson"]:
            prefix = "[SOLVED]" if r["passed"] else "[FAILED]"
            append_lesson(parent_a, f"{prefix} ({r['task_id']}): {r['lesson']}")
    for r in dev_logs["Parent B"]:
        if r["lesson"]:
            prefix = "[SOLVED]" if r["passed"] else "[FAILED]"
            append_lesson(parent_b, f"{prefix} ({r['task_id']}): {r['lesson']}")

    # Phase 2: Prepare Control (prompt-engineered from dev tasks), Baseline, and BROOD Child (crossover)
    print("[PHASE 2] Preparing Baseline, Control, and BROOD Child via mate()...", flush=True)
    baseline_genome = make_baseline(deepcopy(TOOLS))
    control_genome = make_control(model, dev_tasks, deepcopy(TOOLS), 72_000, limits, ledger)
    courtship_id = limits.authorize_courtship([fingerprint(parent_a), fingerprint(parent_b)])
    child_genome = mate(
        parent_a,
        parent_b,
        model,
        run_dir / "children",
        ledger,
        limits,
        seed=0,
        token_cap=8000,
        courtship_id=courtship_id,
    )
    child_genome.meta["birth_score"] = 1.0  # local benchmark record

    # Save frozen contestant genomes
    contestants = {
        "Baseline": baseline_genome,
        "Control": control_genome,
        "Parent A": parent_a,
        "Parent B": parent_b,
        "Child": child_genome,
    }
    for name, g in contestants.items():
        save(g, run_dir / "frozen_contestants" / name.lower().replace(" ", "_"))

    # Phase 3: Blind 5-contestant evaluation on the UNTOUCHED held-out tasks
    print(f"[PHASE 3] Building graders for {len(heldout_tasks)} held-out tasks...", flush=True)
    ho_graders = build_graders(heldout_tasks, task_root, workers=args.workers)
    heldout_tasks = [t for t in heldout_tasks if t["id"] in ho_graders]

    csv_path = root / "bench/local_results.csv"
    fields = ["task_id", "contestant", "kind", "split", "seed", "passed", "diff_bytes", "tokens", "seconds", "cost_usd", "result", "reason"]
    rows = []
    total_jobs = len(heldout_tasks) * len(contestants) * args.seeds
    print(f"[PHASE 3] Running {total_jobs} blind held-out trials ({len(heldout_tasks)} tasks x 5 contestants x {args.seeds} seeds)...", flush=True)

    jobs = [
        (name, g, t, seed)
        for seed in range(args.seeds)
        for t in heldout_tasks
        for name, g in contestants.items()
    ]

    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        stream.flush()
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            fut_map = {
                ex.submit(run_single_task, deepcopy(g), t, task_root, model, ledger, limits, ho_graders[t["id"]], seed=seed): (name, t["id"], seed)
                for name, g, t, seed in jobs
            }
            done = 0
            for fut in as_completed(fut_map):
                name, tid, seed = fut_map[fut]
                done += 1
                try:
                    r = fut.result()
                    row = {
                        "task_id": r["task_id"],
                        "contestant": name,
                        "kind": r["kind"],
                        "split": r["split"],
                        "seed": seed,
                        "passed": r["passed"],
                        "diff_bytes": r["diff_bytes"],
                        "tokens": r["tokens"],
                        "seconds": r["seconds"],
                        "cost_usd": r["cost_usd"],
                        "result": r["result"],
                        "reason": r["reason"],
                    }
                except Exception as exc:
                    t_obj = next(t for t in heldout_tasks if t["id"] == tid)
                    row = {
                        "task_id": tid,
                        "contestant": name,
                        "kind": t_obj["kind"],
                        "split": "heldout",
                        "seed": seed,
                        "passed": False,
                        "diff_bytes": 0,
                        "tokens": 0,
                        "seconds": 0.0,
                        "cost_usd": 0.0,
                        "result": "error",
                        "reason": type(exc).__name__,
                    }
                rows.append(row)
                writer.writerow(row)
                stream.flush()
                print(f"  [{done}/{total_jobs}] {name:9s} {tid} s={seed} passed={str(row['passed']):5s} diff={row['diff_bytes']:4d}B tok={row['tokens']:5d} ${row['cost_usd']:.4f}", flush=True)

    # Aggregate results
    summary = {}
    for name in contestants:
        c_rows = [r for r in rows if r["contestant"] == name]
        by_kind = {}
        for kind in ("A", "B", "Mixed", "Overall"):
            subset = c_rows if kind == "Overall" else [r for r in c_rows if r["kind"] == kind]
            if not subset:
                continue
            by_seed = {}
            for r in subset:
                by_seed.setdefault(r["seed"], []).append(1 if r["passed"] else 0)
            rates = [statistics.mean(v) for v in by_seed.values()]
            by_kind[kind] = {
                "mean": round(statistics.mean(rates), 4),
                "passed": sum(1 for r in subset if r["passed"]),
                "total": len(subset),
            }
        summary[name] = {
            **by_kind,
            "total_cost_usd": round(sum(r["cost_usd"] for r in c_rows), 4),
            "avg_tokens": round(statistics.mean(r["tokens"] for r in c_rows), 1) if c_rows else 0,
        }

    report = {
        "model": args.model,
        "token_cap": TOKEN_CAP,
        "max_steps": MAX_STEPS,
        "timeout": TIMEOUT,
        "seeds": args.seeds,
        "heldout_tasks": [t["id"] for t in heldout_tasks],
        "total_spend_usd": round(limits.accounted_spend(), 4),
        "dev_distillation": {
            who: {"passed": sum(1 for r in rs if r["passed"]), "total": len(rs)}
            for who, rs in dev_logs.items()
        },
        "child_mutation": child_genome.meta["mutation"],
        "child_memory_lines": len(child_genome.memory.splitlines()),
        "summary": summary,
    }
    ev_path = root / "evidence/local_inheritance_benchmark.json"
    ev_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\n=== HELD-OUT BENCHMARK SUMMARY ===", flush=True)
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    main()
