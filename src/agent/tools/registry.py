from dataclasses import dataclass
from typing import Any
from pydantic import BaseModel, ValidationError

from agent.core.errors import AgentError
from agent.tools.schema import (
    StatusInput,
    StatusOutput,
    SearchInput,
    SearchOutput,
    IncidentInput,
    IncidentOutput,
)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    input_schema: type[BaseModel]
    output_schema: type[BaseModel]
    requires_approval: bool = False


REGISTRY = {
    "get_service_status": ToolDefinition("get_service_status", StatusInput, StatusOutput),
    "search_knowledge_base": ToolDefinition("search_knowledge_base", SearchInput, SearchOutput),
    "create_incident": ToolDefinition("create_incident", IncidentInput, IncidentOutput, True),
}


def get_tool(name: str) -> ToolDefinition:
    if name not in REGISTRY:
        raise AgentError("unknown_tool", "Unknown tool; select one from registry")
    return REGISTRY[name]


def validate_input(tool: ToolDefinition, arguments: dict[str, Any]) -> BaseModel:
    try:
        return tool.input_schema.model_validate(arguments)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(map(str, e['loc']))}: {e['type']}"
            for e in exc.errors(include_input=False)[:6]
        )
        raise AgentError("invalid_tool_input", details) from exc


def validate_output(tool: ToolDefinition, result: Any) -> dict[str, Any]:
    try:
        return tool.output_schema.model_validate(result).model_dump(mode="json")
    except ValidationError as exc:
        raise AgentError("invalid_tool_output", "Tool output violates registered schema") from exc
