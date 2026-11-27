# BROOD decisions

- Started 2026-11-28; commits use actual timestamps. This is a new repository at `C:/Users/Dell/brood`.
- The supplied brief is the approved specification. Execute inline, in its prescribed order; no additional design approval is needed.
- Python 3.11 standard library for production; pytest is the only development dependency. Fly's HTTPS proxy terminates TLS; the private app listens on port 8080.
- Official sources read before implementation: https://docs.fly.io/llms.txt, https://docs.fly.io/sprites/api/openapi.json, https://docs.fly.io/sprites/concepts/connectors . Connector calls must use the exact discovered gateway_base_url, without Authorization. Control-plane credentials remain on the operator computer.
- A connector discovery response is not an access grant. Unknown schemas, unavailable connectors, incomplete checkpoint streams, missing usage/cost, and unverified birth scores cause refusal.
- LocalFake means local integration evidence only, never a benchmark measurement or live Sprite evidence. Fake PR URLs use `example.invalid`.
- Held-out task metadata, reference fixes and grader tests are held by the benchmark controller, outside contestant workspaces. The target tests cannot be edited to pass grading.
- Use separate child Sprites when possible. Checkpoint cloning is not assumed; if the API has no cross-Sprite clone, restore a checkpoint into the same Sprite with a fresh child workspace, controlled externally. Never restore the authoritative ledger or kill state.
- An issue watcher polls on incoming `/watch` requests; no always-on scheduler is assumed. Sprite services handle startup after sleep. Public endpoints accept courtship summaries only; task/kill endpoints bind to loopback behind the private Sprite URL and require a configured peer allowlist.
- Shell-capable agents run only in disposable Sprites/workspaces. Path validation alone cannot sandbox arbitrary shell commands. Local shell execution requires an explicit flag.
- Default operator spend ceiling: USD 5, reserve worst-case model cost before every call using operator-approved model rates; one model for all contestants. Do not start a live benchmark until model/rates/connectors and task provenance are validated.
- Setup observations: `sprite` is absent; installed `fly.exe` is blocked by Device Guard; GitHub CLI reports invalid stored logins; system Python has no pytest. These do not prove Fly account status. Passport catalog bootstrap failed with Bash E_ACCESSDENIED; official docs are being fetched directly as the user requires.
