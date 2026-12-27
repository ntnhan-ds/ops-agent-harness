# OpsAgent Harness

Self-contained AI Engineer assessment: an IT operations assistant with a custom LLM/tool execution loop, three mock tools, durable SQLite state, explicit incident approval, bounded retries/timeouts, logs/traces and automated tests.

## Quick start (Windows PowerShell or Linux)

All commands are from the extracted repository root. Install uv and run:

```powershell
uv sync --locked
uv run pytest -q
```

No dataset or SQLite file is committed. Download the existing public MIT dataset and generate local mock tool fixtures:

```powershell
Copy-Item .env.example .env
uv run python scripts/download_data.py
uv run python scripts/init_db.py
uv run python scripts/validate.py
```

No Hugging Face account, token or upload is required. The public objectives are downloaded, while service telemetry and runbooks are deterministic local fixtures because the public dataset does not provide them. Tests use isolated offline fixtures.

### Local model (default)

Start Ollama. The default native adapter uses POST /api/chat; a local or remote OpenAI-compatible adapter remains available. Copy the environment template and prepare an isolated runtime database before running:

```powershell
Copy-Item .env.example .env
if (!(Test-Path data/runtime.local.sqlite)) { Copy-Item data/ops_agent.sqlite data/runtime.local.sqlite }
ollama pull qwen3.5:9b-q8_0
ollama run qwen3.5:9b-q8_0 --think=false
```

Exit the interactive session with /bye. The 9B Q8 model is about 10–11 GB, leaving some VRAM for context and runtime buffers on a 16 GB GPU; check actual placement with ollama ps. If offloading or latency is excessive, reduce LLM_OLLAMA_CONTEXT to 4096 or choose qwen3.5:9b (smaller quantization). Native requests explicitly configure think=false, format=json, num_ctx and num_predict. No real-model metrics have been measured yet.

```dotenv
LLM_PROVIDER=ollama
LLM_BASE_URL=http://127.0.0.1:11434
LLM_MODEL=qwen3.5:9b-q8_0
LLM_JSON_MODE=true
LLM_OLLAMA_THINK=false
LLM_OLLAMA_CONTEXT=8192
LLM_MAX_TOKENS=1024
```

For a local vLLM/LM Studio/OpenAI-compatible server, set LLM_PROVIDER=local, LLM_BASE_URL to its /v1 root and LLM_MODEL to its served model. For a remote API:
```dotenv
LLM_PROVIDER=api
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=YOUR_SUPPORTED_MODEL
LLM_API_KEY=YOUR_KEY
LLM_JSON_MODE=true
```
Use a model that supports chat completions and the configured parameters. If the provider rejects a parameter, choose a compatible model or JSON mode setting. The HTTP adapter deliberately does not inherit ambient proxy environment settings; it uses the configured direct endpoint, TLS defaults, no redirects. API mode sends synthetic objectives and tool observations to the configured external provider; no keys or approval tokens are put in prompts. Never commit .env with secrets. A fresh public clone should copy .env.example to .env.

### Verify model connectivity and run server

```powershell
uv run python scripts/check_llm.py --decision
uv run uvicorn agent.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/docs or import the included Postman collection. The API is synchronous per execution (returns at completion or at approval); use adequate HTTP client timeout. No separate frontend required.

### Example (PowerShell)

```powershell
$base = "http://127.0.0.1:8000/api/v1"
$body = @{ objective = "Check Payment, consult its runbook and severity policy, and create an incident only if severity is high or critical."; scenario_id = "SC004" } | ConvertTo-Json
$r = Invoke-RestMethod -Method Post -Uri "$base/runs" -ContentType "application/json" -Body $body -TimeoutSec 650
$r | ConvertTo-Json -Depth 10
$headers = @{ "X-Run-Token" = $r.run_token }
# Review the exact proposed arguments before deciding. This is a deliberate operator action.
if ($r.status -eq "waiting_approval") {
    $r.approval | ConvertTo-Json -Depth 10
    $decision = Read-Host "Type approved or rejected"
    if ($decision -in @("approved","rejected")) {
        Invoke-RestMethod -Method Post -Uri "$base/runs/$($r.run_id)/approvals/$($r.approval.approval_id)" -Headers $headers -ContentType "application/json" -Body (@{decision=$decision} | ConvertTo-Json) -TimeoutSec 650
    }
}
Invoke-RestMethod -Uri "$base/runs/$($r.run_id)/trace" -Headers $headers | ConvertTo-Json -Depth 15
```

The capability token is returned once from POST /runs. Preserve it; no token recovery in this local demo. Scenario IDs select synthetic snapshots, not actual services. SC001 is healthy API Gateway; SC002 is authentication down; SC004 is Payment high error rate. A real model may choose different behavior: inspect status and trace rather than assuming approval will be proposed.

## API

The start request accepts two optional booleans (default false): `read_only` prevents incident proposals and writes regardless of what the model says; `defer_execution` creates the run and immediately returns the run ID/capability without calling the LLM. Call POST /api/v1/runs/{run_id}/resume using that capability to execute. This lets the client retain the token before a slow call, and recover after disconnection. The run deadline starts at creation, so resume promptly. A normal POST /runs stays synchronous for compatibility.

Example deferred read-only run:
```powershell
$base = "http://127.0.0.1:8000/api/v1"
$r = Invoke-RestMethod -Method Post -Uri "$base/runs" -ContentType "application/json" -Body (@{objective="Check authentication"; scenario_id="SC002"; read_only=$true; defer_execution=$true} | ConvertTo-Json)
$headers = @{"X-Run-Token"=$r.run_token}
Invoke-RestMethod -Method Post -Uri "$base/runs/$($r.run_id)/resume" -Headers $headers -TimeoutSec 650
```

| Method | Path | Purpose |
|---|---|---|
| GET | /health | Configuration health (does not call model) |
| GET | /api/v1/tools | Registered input/output schema and approval metadata |
| POST | /api/v1/runs | Start objective and return run token |
| GET | /api/v1/runs/{run_id} | Status (token required) |
| GET | /api/v1/runs/{run_id}/trace | Execution history (token required) |
| POST | /api/v1/runs/{run_id}/approvals/{approval_id} | Explicit approve/reject with capability |
| POST | /api/v1/runs/{run_id}/resume | Recover abandoned active run after lease expires |

Run token is a random per-run capability; stored as SHA-256 hash. This is a local single-operator demonstration, not a multi-user identity system. Keep API bound to loopback. No direct tool execution endpoint or SQL access is exposed. Evaluation gold labels are never included in model prompts or retrieved by tools.

## Configuration

| Environment key | Default | Meaning |
|---|---|---|
| LLM_PROVIDER | ollama | Native ollama, local OpenAI-compatible, remote api, or limited demo |
| LLM_BASE_URL | http://127.0.0.1:11434 | Native root; use /v1 for OpenAI-compatible |
| LLM_MODEL | qwen3.5:9b-q8_0 | Served model identifier |
| LLM_API_KEY | empty | Required for API; optional local |
| LLM_JSON_MODE | true | Request JSON-object mode if supported |
| LLM_TEMPERATURE | 0.1 | Sampling temperature |
| LLM_MAX_TOKENS | 1024 | Output budget |
| LLM_OLLAMA_THINK | false | Native Ollama reasoning mode |
| LLM_OLLAMA_CONTEXT | 8192 | Native context limit |
| AGENT_MAX_PROMPT_BYTES | 20000 | Serialized prompt input byte guard; not an exact tokenizer count |
| LLM_TIMEOUT_SECONDS | 120 | Per attempt |
| LLM_MAX_RETRIES | 1 | Extra attempts for transient transport/HTTP failures |
| TOOL_TIMEOUT_SECONDS | 5 | Read tool attempt timeout |
| TOOL_MAX_RETRIES | 2 | Extra attempts for retryable read errors |
| AGENT_MAX_STEPS | 10 | Total LLM decisions; malformed counts |
| AGENT_TIMEOUT_SECONDS | 600 | Wall-time budget while active (approval waiting excluded) |
| APPROVAL_TTL_SECONDS | 86400 | Approval expires; checked on decision |
| DATABASE_PATH | data/ops_agent.sqlite | Seed database; .env.example points to an isolated runtime copy |
| LOG_LEVEL | INFO | Structured logs |

## Implementation

```
src/agent/
  api/v1/              aggregate routers only
  main.py              composition root / app lifespan
  config.py            typed env settings
  helper/env/          dotenv and typed values
  helper/log/          centralized structured logs
  plugins/llm/         native Ollama / OpenAI-compatible decision adapters
  core/                schemas, prompt, errors, retry/deadline
  tools/               contracts, registry, mock implementation
  storage/             SQLite transactions, state and trace
  runs/                API, orchestration and approval persistence
  evaluation/          deterministic execution scoring
```

Model output is a validated discriminated JSON action union, not native provider-specific tool calls. This keeps the same harness working with smaller local models and compatible API endpoints. The optional read-only policy is persisted in run_control, checked before proposal and execution, and backed by a SQLite insert guard. The LLM cannot call Python functions, set scenario IDs, supply approval metadata, or access the database directly. Read calls are allowlisted and validated; no dynamic eval/import. Approval is bound to canonical argument hash and run ownership. Repeated identical approval is idempotent, contradictory approvals fail; a rejected call never executes. Incident write, tool-result record and checkpoint are one SQLite transaction. A second incident proposal in the same run is blocked deliberately to prevent ambiguous duplicates in this demo.

Checkpoints survive restart at approval. An expired active lease allows explicit recovery; the remaining active deadline and step budget still apply. Network cancellation cannot guarantee cancellation of computation on the remote LLM host. Timed-out read-only worker threads may finish later but cannot mutate state. SQLite write is local/atomic and not sent to an external service. SQLite lock timeout is bounded separately (2 s), so wall-clock shutdown is cooperative, not an OS hard-kill guarantee. Step/time policy persists on a run; provider and per-call configuration are process settings, so avoid changing .env mid-run.

## Real-model evaluation

Run a small development smoke evaluation:
```powershell
uv run python scripts/evaluate.py --split dev --limit 5 --output outputs/qwen9b_smoke
```
Then run the held-out scenario split:
```powershell
uv run python scripts/evaluate.py --split test --output outputs/qwen9b_test
```
For all 100: use --split all. Run sequentially to avoid VRAM/RAM pressure. The evaluation uses a temporary database copy and simulates operator decisions from ground truth outside the model. Unexpected proposals are rejected. This automatic approval simulator is only in the offline test script, never in the server. Execution trace checks include task completion proxy, tool coverage, required service/output status, document retrieval, approval behavior, incident count/severity, forbidden execution and observed authorization. Final answer factuality is NOT graded; review the saved final responses manually or add an independent evaluator later. Test and dev contain different scenarios but shared services and prompt templates. No claim of generalization.

## Submission and limitations

Submit the public dataset link https://huggingface.co/datasets/MCP-1st-Birthday/smoltrace-incident-management-tasks, your public GitHub source link, the short report and Postman collection. No candidate-owned dataset publication is required by our interpretation of the assessment. No live model results are claimed.

## Demo and evaluation

### Demo without a model

For reviewers without Ollama or an API key, copy .env.example to .env and set `LLM_PROVIDER=demo`. Start the same server and use the read-only and conditional-incident Postman requests exactly as written. DemoClient is a deterministic adapter with only these two objectives; the same registry, tool execution, SQLite checkpoint and approval code runs. It is not a real LLM and is intentionally excluded from both evaluation scripts.

PowerShell:
```powershell
Copy-Item .env.example .env
if (!(Test-Path data/runtime.local.sqlite)) { Copy-Item data/ops_agent.sqlite data/runtime.local.sqlite }
$env:LLM_PROVIDER="demo"
uv run --locked uvicorn agent.main:app --host 127.0.0.1 --port 8000
```
To use the real LLM, remove the temporary override (`Remove-Item Env:LLM_PROVIDER`) and configure .env; restart the server.

### Public Hugging Face data

- [SMOLTRACE Incident Management](https://huggingface.co/datasets/MCP-1st-Birthday/smoltrace-incident-management-tasks): tasks labeled create_incident fetched on demand into data/external (from 101 source rows, MIT metadata). Others use tools outside the assessment.
- [On-Call Agent GRPO](https://huggingface.co/datasets/cdreetz/on-call-agent-grpo-dataset): related incident diagnostic benchmark, reference only.
- Our original 502 fixture records are a separate custom benchmark built for the three required tools and approval ground truth. External prompts are not the source of the synthetic seed.

```powershell
uv run --locked python scripts/fetch_public_data.py
uv run --locked python scripts/evaluate_public.py --limit 5
uv run --locked python scripts/evaluate.py --split test --limit 10
```

The external evaluation is optional, uses a real endpoint, rejects all proposed incidents in a disposable SQLite copy, and measures the proposal/denial path only. It is not a diagnostic accuracy benchmark. Neither real-model evaluation has been run in the delivery environment.

### Publish source code

Create a public GitHub repo, then from the repository root:
```powershell
git init
git add .
git commit -m "Implement operations agent harness"
git branch -M main
git remote add origin https://github.com/YOUR_GITHUB_USERNAME/ops-agent.git
git push -u origin main
```
Review git status before commit: exclude .env, credentials, runtime runs, and downloaded data. Do not commit any seed or runtime database. Verify both public URLs while signed out. Submit public URLs and the short report in the Microsoft Forms; the Postman collection is within postman/.

For development, copy the pristine SQLite seed to a runtime-only file before launching:
```powershell
Copy-Item data/ops_agent.sqlite data/runtime.local.sqlite
$env:DATABASE_PATH="data/runtime.local.sqlite"
```
This keeps the seed reproducible and ignored runtime data out of Git. Run scripts/validate.py against the pristine seed.
#   o p s - a g e n t - h a r n e s s  
 