# BROOD

One personal agent fails a GitHub issue. Two agents exchange summaries and consent to a pairing. A child inherits their prompts and lessons, receives exactly one mutation, passes a birth test, and can then receive the failed task. Tests decide whether its patch earns a PR.

**Current status: both Parents use real connectors; live build incomplete.** Parent A runs privately at https://brood-parent-a-3kx3.sprites.app. Its watcher found a real historical reproduction issue in the owned fork, and an actual model attempt ended with pytest exit code 1. Parent B accepted a summary-only HTTPS handshake and verified OpenRouter and GitHub access. A born Child, real PR and scored model benchmark remain pending. The claim that inheritance beats both parents and a one-prompt specialist is **not established**.

## Run locally

Python 3.11 or later; production modules use the standard library. The tests use pytest 8 because the historical Click suites reject newer pytest deprecations.

```sh
python -m venv .venv
# Linux/macOS:
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/python -m pytest -q
PYTHON=.venv/bin/python sh scripts/demo.sh --local
PYTHON=.venv/bin/python sh scripts/check_no_secrets.sh --files-only
.venv/bin/python -m http.server 8766 --bind 127.0.0.1 --directory web
```

On Windows, use `.venv\Scripts\python.exe -m pip install -e ".[test]"`, then:

```powershell
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m scripts.demo --local
.venv/Scripts/python.exe -m brood.secrets . --files-only
.venv/Scripts/python.exe -m http.server 8766 --bind 127.0.0.1 --directory web
```

Open http://127.0.0.1:8766. The rehearsal exports its family and events into `web/data.json`. The banner says LOCAL REHEARSAL, and the benchmark cells remain unmeasured. Repeating it creates a fresh output folder rather than erasing prior evidence.

The rehearsal executes actual pytest failures and fixes on tiny synthetic fixtures. Sprite lifecycle, the model, and GitHub publication are LocalFakes; its PR URL is deliberately on `example.invalid`. It demonstrates failure, consent, crossover, birth, delegation, rollback, cap refusal, kill refusal and a scoped secret scan. It is not evidence of model performance.

## Components and boundaries

```text
Trusted operator/controller: limits.sqlite + append-only events.jsonl
  |  lives outside worker checkpoints; reserves the family spending budget
  |
  +-- trusted model Sprite ---- adapter ---- Sprites OpenRouter gateway
  |       |
  |       +-- tool queue ---- denied-network execution Sprite
  |                              (no connector permission)
  |
  +-- courtship <--- SUMMARY ONLY ---> partner HTTPS API
  |       |
  |       +-- single-use consent bound to both genome hashes
  |       +-- crossover + one recorded mutation
  |
  +-- checkpoint --> child workspace --> dev birth test
  |                                      | PASS: install/activate child
  |                                      | FAIL: restore/delete/refuse
  |
  +-- artifact --> separate judge Sprite --> GitHub connector --> branch + PR
```

`sprites_adapter.py` owns Sprites/connector transport and LocalFake lifecycle. `llm.py` and `github_adapter.py` own their provider operations. `genome.py` validates on both load and save. `agent.py` counts total model usage, bounds steps/time/output, and runs the test command itself. `worker.py` accepts registered task IDs and starts each attempt in a fresh checkout. `server.py` exposes summary courtship by default; private runtime configuration enables task and kill routes. Visitors cannot submit shell commands, paths, files or genomes.

`mating.py` requires bilateral consent and verified demo scores, then consumes a single-use authorization bound to the exact parent genomes. `birth.py` requires complete A/B specialty scores and compares each with the weaker parent's score. It never activates a failing child. `delegate.py` requires logged evidence of a real failed parent test run, a passing child, and a controller-produced immutable patch bound to an unchanged GitHub base commit.

The controller functions are exercised together by the local rehearsal. The private `/watch` endpoint now polls an owner-configured GitHub repository through its connector; it verified [the attributed historical reproduction issue](https://github.com/sammy-XXIV/brood-click/issues/1). Parent A also sent a summary-only courtship request from its Sprite to Parent B's HTTPS service, which accepted while refusing visitor task, watch and kill requests. Verified demo scores and the complete live controller entrypoint remain pending.

## Sprites setup and credential handling

Read the [Fly agent setup guide](https://fly.io/agent-ready.md), [Sprites agent guide](https://fly.io/sprites/agent-ready.md), [connector documentation](https://docs.fly.io/sprites/concepts/connectors), and [API schema](https://docs.fly.io/sprites/api/openapi.json). The implementation follows these sources; it does not invent a clone API.

Authenticate on the operator computer with `sprite login` and approve **Continue** in the browser. Then:

```sh
python -m scripts.deploy --cli sprite --name brood-parent-a
```

The script creates a private Sprite, uploads only approved project files, registers a service on port 8080, scans the remote workspace/environment, discovers actual connector gateway URLs, and attempts a small OpenRouter smoke call. It records evidence in `.runtime/deployment.json`. It refuses unknown/ambiguous gateways. An existing Sprite must match prior deployment evidence before reuse.

Enable an OpenRouter connector and, for PR publication, a GitHub connector in the Fly dashboard. Require both the `brood-` prefix and the `brood-model` label. Only trusted model brokers receive this label; execution workers do not. Do not put a provider key, GitHub token, Sprites token, `.env`, or host CLI configuration into a Sprite. Gateway requests carry no Authorization header; the platform supplies identity and credentials. The deployment code does not copy the operator's environment.

The default smoke-test model is `openai/gpt-4.1-mini`; the conservative pricing bound is USD 4 per million total tokens. This is an operator-configurable reservation ceiling, not a current-price claim. Availability, pricing bounds, connector access and usage reporting must be verified before a live benchmark.

The current Windows installer release (`2026-11-03`) was installed but blocked by Application Control on this computer. The older CLI explicitly linked by the official manual installation page (`v0.0.1-rc48`) runs. No security policy was changed. Fly authorization is complete. The original login credential was replaced with a `brood-` scoped operator credential and revoked; the replacement was not printed or copied to a Sprite.

Live verification exposed two older Windows CLI incompatibilities: HTTP execution reported missing exit frames, and `file push` converted a Linux destination into a Windows path. The adapter now uses documented WebSocket execution and the documented raw filesystem-write API. Uploads exclude credentials; an unknown exit status is never treated as success.

Sprites features used by the adapters:

- **HTTPS URL:** TLS terminates at Fly; the service listens on 8080. Runtime task URLs must remain private. Public visitor mode exposes summaries only.
- **Sleep/wake:** the service definition is persistent and is intended to restart when an incoming request wakes the Sprite. Service restart after a real checkpoint restore is verified; request-triggered cold wake has not yet been independently measured.
- **Persistent filesystem:** installed application files and genomes survive ordinary sleeps.
- **Checkpoint/restore:** complete NDJSON progress is required. A real checkpoint restored the application and removed a post-checkpoint canary; evidence is in `evidence/checkpoint_restore.json`. The child adapter restores the parent's checkpoint before exporting its restored application into a separate Sprite. This avoids depending on read-only checkpoint mounts that were unavailable in later live checks. This is application inheritance, not an undocumented full-VM clone. The complete failed-birth sequence remains locally verified only.
- **Connectors:** OpenRouter and GitHub adapters use discovered gateway URLs. A real GPT-4.1-mini call through OpenRouter returned the expected response using 21 tokens, with reported cost USD 0.0000156. This is infrastructure evidence, not a benchmark score.

## Limits and execution

Defaults are population 8, three birth attempts per hour, and a USD 5 family ceiling. SQLite transactions reserve population and spend before actions, so simultaneous requests cannot pass the same cap. Failed births still count toward the hourly limit. Every refusal is logged. A `KILL` file or the private kill endpoint stops new work and is checked during commands and between model steps.

The platform rejected the Bubblewrap namespace probe. The live execution path instead separates the trusted model broker and a disposable execution Sprite. Both connector policies require the `brood-model` label; the worker has no label. A live probe confirmed HTTP 403 for both connectors, then externally installed and verified a deny-all network policy. See `evidence/execution_isolation.json`. Generated code can control its worker VM; that VM contains no provider credentials or authoritative controller state.

`QueuedWorkspace` sends tool requests to an operator-side supervisor over Sprites filesystem/exec APIs. The supervisor executes them only on the isolated worker and returns correlated results. It restores the worker checkpoint before each task and reserves the complete task budget outside all checkpoints. Confirmed usage settles the reservation; unknown usage retains it. The broker uses a finite Tasks API hold during model execution. This relay opens no localhost server.

Private runtime services also accept registered owner job IDs through `/task`; arbitrary paths, commands and configurations are refused. The operator uses the authenticated HTTPS Sprites control plane to reach the private service over its local socket. This is an owner relay, not a claim that agents carry platform tokens or directly authenticate each other's private URLs. `server.py` loads an owner-installed `runtime_config.json` automatically; `--summary` forces visitor-only mode.

Restores create pre-restore snapshots, potentially including earlier candidate fixes. The supervisor deletes all task snapshots except its explicit current task/clean base, verifies the remaining API inventory and checks deleted mount paths before allowing work. The real pruning check is recorded in `evidence/checkpoint_pruning.json`. A later cleanup failure correctly killed the family; an execution worker was replaced and both workers passed recovery checks before the controller resumed. Recovery preserves the spend database and refuses if a new kill arrives during verification.

A real unscored fixture task completed through this relay in 54 seconds: 3,145 tokens, USD 0.0014368 reported, with a final successful test execution. The development record includes four earlier refusals/interruptions; this is repeated infrastructure debugging, not pass@1 evidence. See `evidence/remote_agent_smoke.json`. Re-run with `python -m scripts.live_smoke --cli sprite --org YOUR_ORG` after the owned parent and execution resources are recorded locally. Both real workspaces/environments returned zero credential-pattern findings in `evidence/credential_scans.json`.

The registered private task API also completed a real fixture in 36 seconds, using 3,233 tokens at reported cost USD 0.0014876. Use `--transport https` for that owner-relayed path. It remains an infrastructure check, not a benchmark score.

Subsequent timeouts prompted finite Tasks API holds around lifecycle operations and grading, plus bounded 300-second lifecycle deadlines. Agent task limits remain unchanged. Six consecutive real restore/prune/canary checks passed afterward; see `evidence/lifecycle_audit.json`. Later task checkpoint creation exceeded the ordinary 90-second deadline; the native CLI completed `v29`, and restoring it verified the task checkout's exact source hash. Its documented read-only checkpoint mount was unavailable. Restoring before application export is covered locally but a complete live birth is still pending. This is bounded recovery evidence, not a guarantee of provider availability.

The restricted operator token cannot assign connector labels to new Sprites. Parent B's label was assigned through the owner's Fly dashboard; both connector calls are verified in `evidence/partner_handshake.json`. Further child provisioning needs the same owner-side label setup. The connector's label restriction stays enforced.

An additional worker uses the same six pinned pure Python pytest wheels in a venv without pip. Its verified restore took 33 seconds; an empty-worker comparison measured about 5 seconds for native restore and 9 seconds for the API path. These are individual measurements. Scored workers must share the same frozen test environment.

Parent A's unscored Click #3084 attempt used 15,492 tokens (USD 0.0023232 reported), then failed its final tests after 68 seconds. See `evidence/parent_failure.json`. The earlier attempt that never ran tests remains recorded and cannot authorize delegation. Final verification now runs within the remaining task time after a bounded attempt ends; kill and timeout limits still prevent starting more work.

`scripts/check_no_secrets.sh` prints only finding locations/counts, never matching values. Without `--files-only`, it scans the selected workspace and current process environment. A zero finding count is scoped evidence for known patterns, not proof that every conceivable credential is absent from an entire filesystem. The real Sprite workspace/environment scan returned zero credential-pattern findings; see `evidence/sprite_smoke.json`.

## Benchmark and results

The win condition was committed in [bench/WIN_CONDITION.md](bench/WIN_CONDITION.md) before any scored run. Five contestants must use the same base model, tools, task budgets and timeouts: Parent A, Parent B, Child, Control and Baseline. Control gets exactly one prompt-writing call under the matched preparation token ceiling. Frozen genome/manifest hashes prevent silent replacement. Three seeds are independent attempts, not retries.

Task extraction exports a historical fixed revision, reverts selected production files to its parent, retains the regression test, preserves the original issue text, and removes git history. The controller retains provenance and reference revisions outside contestant workspaces. The grader first verifies a failing target, then requires the target to pass and all previously passing cases to remain passing. Protected test edits, runner shadowing, recognized report forgery, missing reports and collection errors fail grading.

Three dev-only Click tasks have original issue/commit provenance in `bench/pilot_manifest.json`. `bench/pilot_validation.json` records task/grader environment validation; it is not a contestant run. Reproduce it with:

```sh
git clone --mirror https://github.com/pallets/click.git /tmp/brood-click.git
python -m scripts.pilot_tasks --git-dir /tmp/brood-click.git
```

The latest task validation accepts the A and B reference fixes, preserving 1,262 and 755 previously passing tests respectively. The Mixed task is still rejected by environment/full-suite validation and is not eligible for scoring. These are checks of historical task construction, not model results.

The complete 24-task corpus, 16/8 split, actual model pilot and full live benchmark remain pending. No held-out task has been used for tuning. `bench/results.csv` intentionally contains only its header.

| Contestant | A | B | Mixed | Overall |
|---|---|---|---|---|
| Parent A | Unmeasured | Unmeasured | Unmeasured | Unmeasured |
| Parent B | Unmeasured | Unmeasured | Unmeasured | Unmeasured |
| Child | Unmeasured | Unmeasured | Unmeasured | Unmeasured |
| Control | Unmeasured | Unmeasured | Unmeasured | Unmeasured |
| Baseline | Unmeasured | Unmeasured | Unmeasured | Unmeasured |

There is no mean or range to report until measurements exist. The preregistered condition requires Child to beat both parents and Control overall and be best or tied on Mixed, across three complete runs. The runner rejects invalid task splits, fake contestants, unequal budgets, and overwriting existing attempts. Incomplete runs cannot establish a win.

## Limitations and remaining acceptance gates

- Account authorization, real Sprite/service creation, remote health/secret scans, real OpenRouter and GitHub requests, execution-worker connector/network denial, a complete model/tool smoke task and a live checkpoint restore are demonstrated. Request-triggered cold wake, the PR loop and full failed-birth rollback remain unverified.
- The full live orchestration/issue-watcher and benchmark execution adapters still need integration and live verification. `scripts/demo.sh` without `--local` deliberately refuses instead of presenting mocks as real.
- Bubblewrap remains unsupported on this Sprite environment. The separate execution-Sprite boundary and a real model/tool relay task are verified; grading historical tasks on that environment remains pending.
- General malicious Python can manipulate the interpreter that runs its tests. Known harness edits/forgeries are rejected, but this grader is not a security proof against arbitrary hostile Python. An independent integrity review of scored patches remains necessary before a headline performance claim.
- Historical public bugs may already be in a base model's training data. Three seeds and eight held-out tasks would still be a small, noisy sample.
- No benchmark scores, spending, PRs, Sprite URLs or Linux verification results have been invented. Completed evidence comprises unit/integration tests, the labeled fake-services rehearsal and the narrow live infrastructure checks above.

See [DECISIONS.md](DECISIONS.md) for assumptions and setup observations, and [PLAN.md](PLAN.md) for the prescribed build order.
