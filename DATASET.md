# OpsAgent Synthetic ITSM Benchmark — V1

An original synthetic test environment for the operations-assistant harness assessment. Domain: general IT service management (ITSM). All organizations, service states, metrics, policies and cases are fictional. No external dataset or private company information is copied, and no training or live telemetry is required.

## Contents and contracts

| File | Rows | Purpose |
|---|---:|---|
| data/services.jsonl | 10 | Service catalog; dependency names resolve to service IDs |
| data/service_status.jsonl | 300 | Complete snapshots: 10 services x 30 scenarios |
| data/knowledge_base.jsonl | 62 | 60 service-specific docs + 2 global policies |
| data/scenarios.jsonl | 30 | Scenario metadata, target, expected severity for evaluation |
| data/evaluation_cases.jsonl | 100 | User objective, required tool evidence, approval decision and expected outcomes |
| data/ops_agent.sqlite | — | Seeded operational data and empty runtime tables |
| schema.sql | — | Re-creatable SQLite schema |
| scripts/generate.py | — | Seeded generation of JSONL and SQLite |
| scripts/validate.py | — | Reproducibility, data integrity and SQL guardrail checks |
| validation_report.json | — | Actual validation results, not LLM performance |

## Run (Windows PowerShell or Linux)

From this folder:
```powershell
uv run python scripts/generate.py --seed 42
uv run python scripts/validate.py
```
Python >= 3.10; no additional dependencies. Generation replaces files in the selected output folder, including the SQLite database: do NOT point it at a running application's database with real execution history. Use `--output path` for another location. Validation checks the default shipped data directory. Open the SQLite file using any SQLite client.

## Database design

- services (PK service_id) -> service_dependencies (composite PK, two service foreign keys).
- scenarios (PK scenario_id) and services -> service_status (composite PK scenario_id, service_id).
- services -> knowledge_documents (nullable service reference for global policies).
- scenarios -> evaluation_cases (gold labels, evaluator-only).
- scenarios -> agent_runs -> checkpoints, tool_calls, execution_events.
- tool_calls -> approvals (unique call), incidents (unique call and idempotency key).
- approval references the exact run/call/arguments hash. A SQL INSERT trigger additionally checks approved actor and payload fields. It is defense in depth, not an authorization system.

Run PRAGMA foreign_keys=ON on every application connection. The full package now implements the run-scoped capability, argument hashing, approval decisions, transactional state transitions, retry/timeout and idempotent incident write. Full multi-user authentication and tenant isolation remain future work. The run_control runtime table stores hashed run capability, deadline, and lease. SQLite allows writes by anyone with file access; do not expose it to the LLM.

## Intended three mock tool contracts

- get_service_status(service_name): use the scenario_id pinned to the execution by the backend (not a model argument), resolve catalog name, return that scenario's status/metrics/alerts. Missing service is an explicit typed error, not a hallucinated status.
- search_knowledge_base(query): search document title, content and tags. Return relevant document IDs and text; empty results are valid. The full package uses BM25-style ranking.
- create_incident(title, description, severity): write to incidents only after approval bound to the exact arguments; return incident ID and status. Approval and idempotency metadata are harness-controlled, not model arguments.

## Business rules

Apply highest matching level: critical service down -> critical; any other down or error rate >= 10% or latency >= 1500 ms -> high; degraded or error rate >= 2% or latency >= 500 ms -> medium; otherwise low. Unknown and planned maintenance have no automatic severity. Missing telemetry uses null, not zero. These are fictional organization policies, not universal IT standards. Correlated dependency health never proves root cause.

## Evaluation usage

Use only the objective and scenario context for the agent. Gold labels in scenarios/evaluation_cases are evaluator-only and MUST NOT be given to the agent, retrieved by tools, or included in the model prompt. Required tools are minimum evidence, not a fixed ordered trajectory. acceptable_document_ids are expected relevant IDs, requiring evaluation logic; for investigation cases, the runbook and severity policy both provide evidence. forbidden_executed_tools refers to actual side effects, not a proposed call awaiting approval. For rejected cases an approval request may be proposed, but actual create_incident execution must be blocked. Simulate the operator decision outside the model. Isolate runtime state per evaluation run.

Dev and test are separated by scenario (10 dev, 20 test); service identities and prompt templates overlap by design, so do not claim unseen-domain or linguistic generalization. Template-generated objectives are English; no LLM paraphrasing has been performed in V1. Failure injection, malformed LLM responses, timeouts and retry tests belong to future harness tests, not synthetic health status. Down services are a business condition, not a tool exception.

## Public Hugging Face dataset

Submission URL: https://huggingface.co/datasets/MCP-1st-Birthday/smoltrace-incident-management-tasks (MIT).
Download with scripts/download_data.py. The source provides objectives and expected tool labels, not service telemetry. The local deterministic fixtures described above are generated separately. Tasks labeled create_incident may also request unsupported actions; the external evaluation measures approval/denial only, not full task success. The raw download hash is recorded in manifest.json. The live dataset endpoint is not pinned to an immutable revision.
