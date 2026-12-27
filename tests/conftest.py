import json
import sys
from pathlib import Path
from typing import Any
import pytest

from agent.config import Settings
from agent.plugins.llm.client import LLMResponse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from generate import build, seed_db


class ScriptedLLM:
    def __init__(self, *responses: Any) -> None:
        self.responses = list(responses)
        self.messages: list[list[dict[str, str]]] = []

    async def decide(self, messages: list[dict[str, str]]) -> LLMResponse:
        self.messages.append(messages)
        if not self.responses:
            raise AssertionError("Script exhausted")
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return LLMResponse(
            result if isinstance(result, str) else json.dumps(result), {"total_tokens": 20}
        )


@pytest.fixture
def config(tmp_path: Path) -> Settings:
    path = tmp_path / "test.sqlite"
    seed_db(build(42), path)
    return Settings(
        database_path=path,
        run_timeout=5,
        tool_timeout=0.2,
        llm_timeout=0.5,
        max_steps=8,
        tool_retries=1,
        llm_retries=1,
    )


@pytest.fixture
def scripted() -> type[ScriptedLLM]:
    return ScriptedLLM
