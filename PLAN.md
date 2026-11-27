# BROOD implementation plan

Goal: a testable, credential-free agent family on Sprites, with independently graded evidence.
Spec: the user's BROOD Build Brief, reflected in DECISIONS.md.
Architecture: adapters separate external services from agent policy; a controller owns limits, ledger, checkpoints and grading. Visiting peers receive summaries only.

Global constraints: Python 3.11+, minimal dependencies, no secrets in Sprite, fail closed, honest timestamps and results. Build in the user's order. No held-out tuning.

Review focus: traversal and symlinks; malformed model/peer responses; partial checkpoint failure; concurrent reservations and persistent kill; grader tampering and missing usage.

1. Adapters: write `tests/test_adapters.py`; run red; implement `sprites_adapter.py`, `llm.py`, `github_adapter.py`, safe transport. Verify local checkpoint/restore, fake LLM tool replies and fake PR; commit.
2. Genomes: write validation/roundtrip/limits tests; run red; implement `genome.py` and parent folders; verify and commit.
3. Runtime: write bounded loop/API/ledger tests; run red; implement `agent.py`, `server.py`, `ledger.py`; verify and commit.
4. Live deployment gate: read official authentication/install docs; provision one Sprite only with valid operator authentication. Discover and test connector from inside; scan workspace and environment; record evidence or precise blocker; commit deployment script.
5. Reproduction: write refusal/rollback/concurrency tests; run red; implement `mating.py`, `birth.py`, `limits.py`; verify and commit.
6. Delegation: write clean-checkout/failed-tests/no-PR tests; run red; implement `delegate.py`; run fake integration then one authorized real issue if available; commit.
7. Benchmark: pre-register WIN_CONDITION.md before results; tests for grading/tampering/splits; implement historical task extraction and immutable grader, 3-task pilot then full runs only with valid provenance and real connector. Commit.
8. Demo: build static dashboard and data export; implement local and live demo modes and secret scanner. Verify executable flows; commit.
9. Evidence: full benchmark only when gates pass; README reports observed results and incomplete criteria explicitly; run full test suite, secret scan and git diff check; final commit.

Completion means the user's definition of done, not merely green local tests. External blockers remain listed as incomplete.
