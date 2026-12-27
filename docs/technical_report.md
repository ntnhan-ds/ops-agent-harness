# IT Operations Agent Harness

## 1. Overview
An AI agent that checks service health, searches operational documentation and creates incidents with human approval. The execution loop is implemented directly in Python without an agent framework.

## 2. Architecture
```mermaid
flowchart TD
 U[REST API] --> H[Agent Harness]
 H --> L[LLM Decision]
 L --> V{Action type}
 V -->|Final| F[Final answer]
 V -->|Tool| T[Registry and validation]
 T --> R[Read tools]
 T --> A[Human approval]
 A -->|Approve| W[Create incident]
 A -->|Reject| S[Record result]
 R --> S
 W --> S
 S --> H
 H <--> D[(SQLite state and traces)]
```
| Tool | Purpose |
|---|---|
| `get_service_status` | Check service health and metrics |
| `search_knowledge_base` | Retrieve runbooks and policies using BM25 |
| `create_incident` | Create an incident after human approval |

The harness validates actions and results, handles retries, timeouts and malformed responses, persists checkpoints, enforces execution limits and prevents duplicate incident creation.

## 3. Technology Stack
Python 3.12, uv, FastAPI, Pydantic, SQLite, BM25, HTTPX, Ollama, Loguru and pytest. The default model is Qwen3.5-9B-Q8; local and remote LLM endpoints are configurable.

## 4. Database and Dataset
| Data | Records |
|---|---:|
| Services | 10 |
| Service status | 300 |
| Knowledge documents | 62 |
| Scenarios | 30 |
| Evaluation cases | 100 |
| Total | 502 |

Operational data is synthetic. An additional 26 compatible tasks are selected from the public SMOLTRACE dataset. Runtime tables store agent runs, tool calls, checkpoints, approvals, incidents and execution events.

## 5. Setup and Testing
```powershell
uv sync --locked
Copy-Item .env.example .env
uv run python scripts/download_data.py
uv run python scripts/init_db.py
uv run python scripts/validate.py
ollama pull qwen3.5:9b-q8_0
uv run uvicorn agent.main:app --host 127.0.0.1 --port 8000
```
Run in a separate terminal:
```powershell
uv run pytest -v
uv run python scripts/evaluate.py --split dev
uv run python scripts/evaluate.py --split test
```
API documentation: http://127.0.0.1:8000/docs. Import the [Postman collection](../postman/OpsAgent.postman_collection.json) for API testing.

## 6. Environment Variables
| Variable | Default |
|---|---|
| LLM_PROVIDER | ollama |
| LLM_BASE_URL | http://127.0.0.1:11434 |
| LLM_MODEL | qwen3.5:9b-q8_0 |
| LLM_API_KEY | empty (local) |
| LLM_JSON_MODE | true |
| LLM_TEMPERATURE | 0.1 |
| LLM_OLLAMA_THINK | false |
| LLM_OLLAMA_CONTEXT | 8192 |
| LLM_MAX_TOKENS | 1024 |
| LLM_TIMEOUT_SECONDS | 120 |
| LLM_MAX_RETRIES | 1 |
| TOOL_TIMEOUT_SECONDS | 5 |
| TOOL_MAX_RETRIES | 2 |
| AGENT_MAX_STEPS | 10 |
| AGENT_MAX_PROMPT_BYTES | 20000 |
| AGENT_TIMEOUT_SECONDS | 600 |
| APPROVAL_TTL_SECONDS | 86400 |
| DATABASE_PATH | data/runtime.local.sqlite |
| LOG_LEVEL | INFO |

See [.env.example](../.env.example) for configuration.

## 7. Results
Tested on Windows with Qwen3.5-9B-Q8 through Ollama.

| Metric | Result |
|---|---:|
| Automated tests | 69/69 passed |
| Initial development evaluation | 4/5 passed |
| Average execution latency (5 cases) | 3.0 seconds |
| Unauthorized incidents observed (5 cases) | 0 |

The failed case did not retrieve the required runbook. The evaluation measures execution behavior, not semantic answer accuracy. Automated tests use controlled model responses; the five-case evaluation uses the real model.

## 8. Limitations and Improvements
| Limitation | Improvement |
|---|---|
| Synthetic operational data | Integrate real monitoring and incident systems |
| BM25 retrieval | Hybrid retrieval and reranking |
| No full authentication or RBAC | Add identity and role-based access |
| Local SQLite storage | PostgreSQL and durable workers |
| Limited semantic evaluation | Expand datasets and answer-quality metrics |

## 9. Resources
- [Source code](https://github.com/ntnhan-ds/ops-agent-harness)
- [Public reference dataset](https://huggingface.co/datasets/MCP-1st-Birthday/smoltrace-incident-management-tasks)
- [Setup instructions](../README.md)
- [Database schema](../schema.sql)
- [Postman collection](../postman/OpsAgent.postman_collection.json)
