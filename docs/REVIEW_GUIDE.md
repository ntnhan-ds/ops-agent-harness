# Architecture walkthrough

The assessment evaluates an execution harness, not model training. The model is treated as an unreliable decision provider. The harness is authoritative for state transitions and side effects.

## Where to read first

1. runs/service.py — manual decision loop; reserve step, request decision, validate, propose, wait or execute, persist observation, repeat.
2. core/executor.py — attempt deadline, bounded retry, transient versus permanent failures.
3. tools/registry.py — only three registered names, typed input and output contracts.
4. runs/repository.py — run capability, transaction, state checkpoint, approval and lease.
5. storage/db.py + schema.sql — relational state and mandatory approval/read-only insertion guards.
6. plugins/llm/client.py — common decision interface, native Ollama or OpenAI-compatible adapter.
7. tests/ — deterministic controlled failures and integration tests, independent of model hardware.

## State transitions

```mermaid
stateDiagram-v2
    [*] --> created
    created --> running: start or resume
    running --> waiting_approval: validated incident proposal
    waiting_approval --> running: approve or reject
    waiting_approval --> failed: decision after expiry
    running --> completed: valid final answer
    running --> failed: permanent unrecoverable error
    running --> limit_reached: step, time or context byte limit
    completed --> [*]
    failed --> [*]
    limit_reached --> [*]
```

The read-only flag is validated from the API request, not inferred from the model, and survives restart. A normal run still needs per-call human approval for any incident. Approval belongs to one specific call and canonical argument hash. Model responses never grant permissions.

## Main tradeoffs

- One tool per decision: simpler ordering, replay, approval and model prompts; parallel reads could improve latency in a future release.
- SQLite: adequate for a local mock, durable transactions; use an authenticated API, durable job queue and PostgreSQL if scaling.
- Read retries only for transient failures. Mock write uses a short transaction, not blind retries. Real external writes need receiver-side idempotency and reconciliation.
- Deferred start is available to return the run token before a long decision loop. It is not a background queue; call resume explicitly.
- Byte budget is a conservative size guard, not an exact tokenizer count.
- No training pipeline is required. JSONL fixtures define mock operational evidence and benchmark expectations; public incident tasks are separate.
