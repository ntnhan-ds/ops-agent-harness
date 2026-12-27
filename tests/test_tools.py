import pytest
from agent.core.errors import AgentError
from agent.tools import implementations as tools
from agent.tools.registry import get_tool, validate_input, validate_output


def test_status(config):
    result = tools.get_service_status(config.database_path, "SC002", "Authentication")
    assert validate_output(get_tool("get_service_status"), result)["status"] == "down"


def test_search(config):
    result = tools.search_knowledge_base(config.database_path, "payment degradation runbook")
    assert any(d["document_id"] == "KB-PAYMENT-RUN" for d in result["documents"])
    assert validate_output(get_tool("search_knowledge_base"), result)


def test_empty_search(config):
    assert tools.search_knowledge_base(config.database_path, "zyzzxyqzz")["documents"] == []


def test_unknown_service(config):
    with pytest.raises(AgentError, match="not found"):
        tools.get_service_status(config.database_path, "SC002", "absent")


@pytest.mark.parametrize(
    "tool,args",
    [
        ("get_service_status", {}),
        ("get_service_status", {"service_name": 1}),
        ("get_service_status", {"service_name": "payment", "scenario_id": "SC001"}),
        ("search_knowledge_base", {"query": "  "}),
        ("create_incident", {"title": "x", "description": "x", "severity": "super"}),
        (
            "create_incident",
            {"title": "x", "description": "x", "severity": "high", "approval": True},
        ),
    ],
)
def test_invalid_input(tool, args):
    with pytest.raises(AgentError) as error:
        validate_input(get_tool(tool), args)
    assert error.value.code == "invalid_tool_input"


@pytest.mark.parametrize(
    "tool,result",
    [
        ("get_service_status", {"status": "healthy"}),
        ("search_knowledge_base", {"documents": "text", "total_results": 1}),
        ("create_incident", {"status": "failed"}),
    ],
)
def test_invalid_output(tool, result):
    with pytest.raises(AgentError) as error:
        validate_output(get_tool(tool), result)
    assert error.value.code == "invalid_tool_output"
