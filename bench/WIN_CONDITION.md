# BROOD preregistration — 2026-11-28

Written before any benchmark result. No held-out measurements have been run.

Child wins only if its held-out pass@1, averaged across seeds 0, 1 and 2,
is strictly greater than Parent A, Parent B and Control, and its Mixed
pass@1 is best or tied among all five contestants (including Baseline).
Otherwise report that this win condition was not established.

Task set: 24 independently audited historical Python bug fixes: 8 A, 8 B,
8 Mixed. Dev 16; held-out 8 (3 A, 2 B, 3 Mixed). Never use held-out tasks
for prompt writing, courtship, memory, birth or selecting a child. Freeze
manifest, all five genomes, model, test environment, budgets, timeout,
preparation cost and seed schedule before the first held-out execution.

Every attempt starts from the same clean checkpoint, without repository
history or reference fixes. All contestants get the same base model,
enabled tools at start, task token ceiling, timeout and one attempt.
Three seeds mean three independent runs per contestant, never retries.
Do not update genomes between scored tasks or after seeing held-out data.

Control receives one model call to write a specialist prompt, with the
same preparation token ceiling as the measured courtship and crossover
budget; its input is the dev-only task descriptions, never reference fixes
or held-out descriptions. Its tools and initial memory match the other
contestants' shared tool interface; it inherits no parent memories.

PASS requires the original target test to fail before and pass after,
with every initially passing test still passing. A collection error,
missing tests, edited protected tests, timeout, invalid usage accounting,
limit refusal or incomplete checkpoint restoration counts as failure.

Report mean and min–max across the three seeds for A, B, Mixed and Overall;
also report raw outcomes, token usage, elapsed seconds and diff bytes.
Keep Control and Baseline in every table even when they win. Report small
sample size, training/test contamination risk in public historical fixes,
and model/provider nondeterminism. Fake runs are never scored as evidence.
If fewer than the planned live attempts finish, label the run incomplete
and do not claim the preregistered condition was met.
