# OpsAgent Harness — Technical Report (V1.3)

## Problem and approach

The assessment asks for an execution harness, not a trained model. We selected a fictional general IT operations environment (ITSM) because the three specified tools naturally map to monitoring, documentation retrieval and incident creation. Synthetic fixtures make demonstrations reproducible, confidential-data-free and testable.

## Architecture

```mermaid
flowchart TD
    U[API / Postman] --> H[Custom Agent Loop]
    H --> L[Native Ollama / OpenAI-compatible LLM adapter]
    L --> H
    H --> V[Parse action and validate tool schema]
    V --> P{Write tool?}
    P -- No --> R[Read executor: timeout retry validate]
    P -- Yes --> A[Checkpoint and explicit approval]
    A -- Reject --> H
    A -- Approve --> W[Atomic incident transaction]
    R --> H
    W --> H
    H --> S[(SQLite state and trace)]
```

A model returns one JSON action: tool call or final answer. A discriminated schema and allowlisted registry prevent arbitrary functions and extra arguments. The backend controls scenario context, tool execution, run state, errors and approval, independently of model selection.

## Data and database

502 generated records: 10 services, 300 service observations, 62 knowledge documents, 30 scenarios, 100 benchmark objectives (35 dev and 65 test). Read tools access only operational information, not expected labels. BM25 uses title/content/tags. Runtime state is initially empty. Data generation is seeded and documented in DATASET.md.

```mermaid
erDiagram
    SERVICES ||--o{ SERVICE_STATUS : has
    SCENARIOS ||--o{ SERVICE_STATUS : contains
    SERVICES ||--o{ SERVICE_DEPENDENCIES : depends
    SERVICES o|--o{ KNOWLEDGE_DOCUMENTS : describes
    SCENARIOS ||--o{ EVALUATION_CASES : tests
    SCENARIOS ||--o{ AGENT_RUNS : executes
    AGENT_RUNS ||--|| RUN_CONTROL : protects
    AGENT_RUNS ||--o{ CHECKPOINTS : saves
    AGENT_RUNS ||--o{ TOOL_CALLS : invokes
    AGENT_RUNS ||--o{ EXECUTION_EVENTS : traces
    TOOL_CALLS ||--o| APPROVALS : authorizes
    TOOL_CALLS ||--o| INCIDENTS : creates
```

Approval is a separate state transition. Explicit read-only runs are enforced during proposal and execution and by a database insert trigger. Deferred runs return the run capability before invoking the LLM; the client resumes via the existing resume endpoint. An input byte budget stops oversized histories without silently dropping observations. It is not an exact tokenizer guarantee. The operator reviews exact arguments, then explicitly approves or rejects using a run-scoped random capability. Canonical argument hash, run ownership, unique call and idempotency keys and an SQL insertion guard prevent bypass and duplicate inserts within the simulated application. An approved local write, result and checkpoint commit atomically. Runtime concurrency uses a SQLite transaction plus expiring execution lease.

## Requirements traceability

| Assessment requirement | Implementation / evidence |
|---|---|
| Accept objective | POST /api/v1/runs; Pydantic request validation |
| LLM/tool loop | runs/service.py; pluggable adapter |
| Validate inputs/outputs | tools/registry.py and schema.py |
| State and history | checkpoint table; persisted trace; restart/resume test |
| Tool errors, timeouts, retry, malformed response | core/executor.py; parse repair; fault injection tests |
| Execution limits | persisted max steps and active deadline |
| User approval before incident | Approval Manager state; capability and hash; no incident until authorized |
| Logs/traces | structured server log and GET run trace |
| Important tests | pytest suite and validation report |

## Observed results and evaluation plan

Technical suite results are recorded in test_report.txt (scripted LLM decisions, real SQLite, simulated HTTP endpoint, API integration). Dataset validation is in validation_report.json. These are reliability tests, not a claim about real-model accuracy. Real-model execution metrics are produced by scripts/evaluate.py, with deterministic task-success proxy, tool coverage, service argument/status matching, retrieval, approval behavior, severity, forbidden execution and side-effect checks. See test_report.txt for the verified suite result. No real-model results yet. The default local model is Qwen3.5 9B Q8, using the native Ollama adapter with explicit non-thinking and 8192 context options; an OpenAI-compatible adapter remains selectable. Full GPU placement depends on free VRAM and context. A deterministic two-objective demo supports reviewers without a model and is not considered an LLM benchmark. Answer factuality is not scored and should be reviewed separately. See README for LLm connectivity and benchmark commands.

## External dataset

The public [SMOLTRACE Incident Management dataset](https://huggingface.co/datasets/MCP-1st-Birthday/smoltrace-incident-management-tasks) provides 101 incident workflow tasks. We fetched the source and retained 26 create_incident tasks with original metadata and source indexes. The optional external evaluator uses a disposable database and rejects all incident proposals; it evaluates proposal/approval behavior only. These tasks are not the source of the 502 original synthetic records. The public [On-Call Agent GRPO dataset](https://huggingface.co/datasets/cdreetz/on-call-agent-grpo-dataset) is a domain reference. The existing SMOLTRACE public URL is the dataset submission link; no candidate upload is required.

## Technology and deployment

Python 3.12, uv lockfile, FastAPI, Pydantic v2, httpx, Loguru, SQLite, pytest, parameterized SQL and direct BM25. Environment variables and Postman usage in README. Ollama native and OpenAI-compatible HTTP adapters implement the same internal LLMClient protocol. Native Ollama controls thinking and context explicitly; the OpenAI-compatible adapter is available for vLLM, LM Studio and cloud endpoints. Actual provider behavior must be checked.

## Limitations and future improvements

- Synthetic templates and overlapping service names do not represent arbitrary real business requests. Evaluate more diverse objectives and real-world runbooks before production use.
- No full identity/RBAC or tenant isolation; local per-run bearer capability only. Deploy behind authenticated gateway, use secure secret store, audit policy and authorization service. Do not expose the demo publicly.
- Local SQLite write transaction is not equivalent to external incident-system exactly-once semantics. For external systems, use receiver-supported idempotency and reconciliation, transactional outbox and durable job workers.
- One incident proposal per execution on purpose. Human wait excluded from active deadline, expiry checked at approval; no background expiry sweeper. Crash may need explicit resume after lease expires and is still bounded by original deadline.
- Retries limited to recoverable errors. Client timeout does not forcibly kill model computation or read-only worker thread. DB local lock timeout can add bounded latency.
- Strict JSON output and input/output validation protect execution but do not guarantee semantic correctness or prompt-injection immunity. Humans review side effects.
- Real model evaluation, public GitHub publication, actual production monitoring and slide/report submission remain separate steps.


## Assessment scope

The central execution loop is implemented directly using Python and asyncio. No agent framework manages tool selection, state, retries, approval, or termination. FastAPI supplies HTTP transport, Pydantic validates contracts, and SQLite persists execution. The model is a replaceable decision component, not an authority. This is a working local mock harness, not a multi-tenant incident platform. The mock incident write is transactional in SQLite; a real external service would need supported idempotency and reconciliation.

## Dataset distribution
The source repository excludes downloaded data and runtime databases. Run scripts/download_data.py to fetch public objectives and generate local fixtures, then scripts/init_db.py. Tests generate isolated fixtures without network access. The external evaluator measures approval/denial behavior only. Public tasks may include unsupported tools; the harness must not invent them. The live endpoint is mutable; a content hash is recorded for reproducibility.
