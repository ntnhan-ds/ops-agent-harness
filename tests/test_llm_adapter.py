import asyncio
import json
import time
from threading import Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from pydantic import SecretStr
from agent.config import Settings
from agent.core.errors import AgentError
from agent.plugins.llm.client import OpenAICompatibleClient, OllamaClient


@pytest.fixture
def endpoint():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, body, self.headers.get("Authorization")))
            response = {
                "choices": [{"message": {"content": '{"type":"final","answer":"ready"}'}}],
                "usage": {"total_tokens": 12},
            }
            if self.path == "/api/chat":
                response = {
                    "done": True,
                    "done_reason": "stop",
                    "message": {
                        "content": '{"type":"final","answer":"ready"}',
                        "thinking": "not used",
                    },
                    "prompt_eval_count": 8,
                    "eval_count": 4,
                }
                if body["model"] == "truncated":
                    response["done_reason"] = "length"
                if body["model"] == "agent-loop":
                    history = json.loads(body["messages"][-1]["content"])["history"]
                    if not history:
                        action = {
                            "type": "tool_call",
                            "tool_name": "get_service_status",
                            "arguments": {"service_name": "authentication"},
                        }
                    elif history[-1]["tool_name"] == "get_service_status":
                        action = {
                            "type": "tool_call",
                            "tool_name": "create_incident",
                            "arguments": {
                                "title": "Authentication outage",
                                "description": "Observed service down",
                                "severity": "critical",
                            },
                        }
                    else:
                        action = {"type": "final", "answer": "Incident created."}
                    response["message"]["content"] = json.dumps(action)
            code = 429 if body["model"] == "rate-limit" else 200
            if body["model"] == "bad-envelope":
                response = {"bad": True}
            if body["model"] == "slow":
                time.sleep(0.15)
            encoded = json.dumps(response).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            try:
                self.wfile.write(encoded)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    yield f"http://127.0.0.1:{server.server_port}/v1", received
    server.shutdown()
    worker.join()
    server.server_close()


def test_local_adapter_http(endpoint):
    url, received = endpoint
    c = OpenAICompatibleClient(Settings(base_url=url, model="local-model"))
    result = asyncio.run(c.decide([{"role": "user", "content": "ping"}]))
    assert result.usage["total_tokens"] == 12
    assert received[0][0] == "/v1/chat/completions"
    assert received[0][1]["response_format"] == {"type": "json_object"}
    assert received[0][2] is None


def test_api_adapter_http(endpoint):
    url, received = endpoint
    c = OpenAICompatibleClient(
        Settings(
            provider="api",
            base_url=url,
            model="remote",
            api_key=SecretStr("test-only"),
            json_mode=False,
        )
    )
    asyncio.run(c.decide([{"role": "user", "content": "ping"}]))
    assert received[0][2] == "Bearer test-only"
    assert "response_format" not in received[0][1]


@pytest.mark.parametrize(
    "model,code,retryable",
    [("rate-limit", "llm_http", True), ("bad-envelope", "malformed_llm_response", False)],
)
def test_llm_http_errors(endpoint, model, code, retryable):
    url, _ = endpoint
    c = OpenAICompatibleClient(Settings(base_url=url, model=model))
    with pytest.raises(AgentError) as error:
        asyncio.run(c.decide([{"role": "user", "content": "ping"}]))
    assert error.value.code == code and error.value.retryable == retryable


def test_native_ollama_adapter_http(endpoint):
    url, received = endpoint
    c = OllamaClient(
        Settings(provider="ollama", base_url=url.removesuffix("/v1"), model="local-model")
    )
    response = asyncio.run(c.decide([{"role": "user", "content": "ping"}]))
    assert response.usage == {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12}
    assert received[0][0] == "/api/chat"
    payload = received[0][1]
    assert payload["think"] is False and payload["format"] == "json"
    assert payload["options"]["num_ctx"] == 8192
    assert payload["options"]["num_predict"] == 1024


@pytest.mark.parametrize(
    "model,code",
    [
        ("truncated", "malformed_llm_response"),
        ("bad-envelope", "malformed_llm_response"),
        ("rate-limit", "llm_http"),
    ],
)
def test_native_ollama_adapter_errors(endpoint, model, code):
    url, _ = endpoint
    c = OllamaClient(Settings(provider="ollama", base_url=url.removesuffix("/v1"), model=model))
    with pytest.raises(AgentError) as error:
        asyncio.run(c.decide([{"role": "user", "content": "ping"}]))
    assert error.value.code == code


def test_native_ollama_transport_timeout(endpoint):
    url, _ = endpoint
    c = OllamaClient(
        Settings(
            provider="ollama", base_url=url.removesuffix("/v1"), model="slow", llm_timeout=0.03
        )
    )
    with pytest.raises(AgentError) as error:
        asyncio.run(c.decide([{"role": "user", "content": "ping"}]))
    assert error.value.code == "llm_transport" and error.value.retryable


def test_native_http_full_harness_flow(endpoint, config):
    from agent.core.schema import StartRequest
    from agent.runs.service import AgentHarness
    from agent.runs.repository import trace
    from agent.storage.db import connect

    url, received = endpoint
    settings = config.model_copy(
        update={"provider": "ollama", "base_url": url.removesuffix("/v1"), "model": "agent-loop"}
    )
    h = AgentHarness(settings)

    async def scenario():
        r = await h.start(
            StartRequest(
                objective="Check authentication and create an incident if down", scenario_id="SC002"
            )
        )
        assert r["status"] == "waiting_approval"
        assert len(received) == 2
        with connect(h.path) as db:
            assert db.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 0
        final = await h.approve(
            r["run_id"], r["run_token"], r["approval"]["approval_id"], "approved"
        )
        assert final["status"] == "completed" and len(received) == 3
        with connect(h.path) as db:
            assert db.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 1
        events = trace(h.path, r["run_id"])
        approved = next(e["event_id"] for e in events if e["event_type"] == "approval_approved")
        write = next(
            e["event_id"]
            for e in events
            if e["event_type"] == "tool_result" and e["payload"]["tool_name"] == "create_incident"
        )
        assert approved < write
        assert all(item[1]["think"] is False for item in received)

    asyncio.run(scenario())
