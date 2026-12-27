from dataclasses import dataclass
from typing import Protocol

import httpx
from agent.config import Settings
from agent.core.errors import AgentError


@dataclass(frozen=True)
class LLMResponse:
    content: str
    usage: dict[str, int]


class LLMClient(Protocol):
    async def decide(self, messages: list[dict[str, str]]) -> LLMResponse: ...


async def post_json(settings: Settings, path: str, payload: dict) -> dict:
    headers = {}
    if settings.api_key.get_secret_value():
        headers["Authorization"] = f"Bearer {settings.api_key.get_secret_value()}"
    try:
        async with httpx.AsyncClient(
            timeout=settings.llm_timeout, follow_redirects=False, trust_env=False
        ) as client:
            response = await client.post(
                settings.base_url.rstrip("/") + path, json=payload, headers=headers
            )
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        raise AgentError("llm_transport", "LLM endpoint unavailable or timed out", True) from exc
    if response.status_code >= 400:
        raise AgentError(
            "llm_http",
            f"LLM returned HTTP {response.status_code}",
            response.status_code in (408, 429) or response.status_code >= 500,
        )
    if response.status_code >= 300:
        raise AgentError("llm_http", f"Unexpected HTTP {response.status_code}")
    try:
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError("Expected object")
        return body
    except ValueError as exc:
        raise AgentError(
            "malformed_llm_response", "LLM HTTP response was not a JSON object"
        ) from exc


def read_content(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 50000:
        raise AgentError("malformed_llm_response", "LLM response did not contain valid content")
    return value


def token_counts(value: dict) -> dict[str, int]:
    return {
        key: count
        for key, count in value.items()
        if isinstance(count, int) and not isinstance(count, bool) and count >= 0
    }


class OpenAICompatibleClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def decide(self, messages: list[dict[str, str]]) -> LLMResponse:
        s = self.settings
        payload = {
            "model": s.model,
            "messages": messages,
            "temperature": s.temperature,
            "max_tokens": s.max_tokens,
            "stream": False,
        }
        if s.json_mode:
            payload["response_format"] = {"type": "json_object"}
        body = await post_json(s, "/chat/completions", payload)
        try:
            choice = body["choices"][0]
            if choice.get("finish_reason") in {"length", "content_filter"}:
                raise AgentError(
                    "malformed_llm_response", "LLM stopped before completing an action"
                )
            content = read_content(choice["message"]["content"])
            usage = token_counts(body.get("usage") or {})
            return LLMResponse(content, usage)
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise AgentError(
                "malformed_llm_response", "LLM HTTP response did not contain valid content"
            ) from exc


class OllamaClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def decide(self, messages: list[dict[str, str]]) -> LLMResponse:
        s = self.settings
        payload = {
            "model": s.model,
            "messages": messages,
            "stream": False,
            "think": s.ollama_think,
            "options": {
                "temperature": s.temperature,
                "num_ctx": s.ollama_context,
                "num_predict": s.max_tokens,
            },
        }
        if s.json_mode:
            payload["format"] = "json"
        body = await post_json(s, "/api/chat", payload)
        try:
            if body.get("done") is not True or body.get("done_reason") == "length":
                raise AgentError("malformed_llm_response", "Ollama did not complete an action")
            content = read_content(body["message"]["content"])
            counts = token_counts(body)
            usage = {}
            if "prompt_eval_count" in counts:
                usage["prompt_tokens"] = counts["prompt_eval_count"]
            if "eval_count" in counts:
                usage["completion_tokens"] = counts["eval_count"]
            if len(usage) == 2:
                usage["total_tokens"] = sum(usage.values())
            return LLMResponse(content, usage)
        except (KeyError, TypeError, AttributeError) as exc:
            raise AgentError(
                "malformed_llm_response", "Ollama response did not contain valid content"
            ) from exc


def create_llm_client(settings: Settings) -> LLMClient:
    if settings.provider == "ollama":
        return OllamaClient(settings)
    if settings.provider == "demo":
        from agent.plugins.llm.demo import DemoClient

        return DemoClient()
    return OpenAICompatibleClient(settings)
