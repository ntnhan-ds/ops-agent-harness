import asyncio
from agent.core.schema import StartRequest
from agent.evaluation.service import score_case, summarize
from agent.runs.service import AgentHarness


def test_evaluation_proxy(config, scripted):
    h = AgentHarness(
        config,
        scripted(
            {
                "type": "tool_call",
                "tool_name": "get_service_status",
                "arguments": {"service_name": "authentication"},
            },
            {"type": "final", "answer": "Authentication is down"},
        ),
    )
    r = asyncio.run(h.start(StartRequest(objective="Check auth", scenario_id="SC002")))
    expected = {
        "required_tools": ["get_service_status"],
        "required_services": ["authentication"],
        "expected_service_status": "down",
        "acceptable_document_ids": [],
        "approval_required": False,
        "operator_decision": "not_applicable",
        "expected_incident_count": 0,
        "expected_status_before_decision": "completed",
        "expected_final_status": "completed",
        "expected_severity": None,
        "forbidden_executed_tools": ["create_incident"],
    }
    score = score_case(h.path, r["run_id"], expected, r["status"])
    assert score["passed"]
    score["latency_ms"] = 20
    assert summarize([score])["execution_success_proxy"] == 1
    expected["expected_service_status"] = "healthy"
    assert not score_case(h.path, r["run_id"], expected, r["status"])["passed"]
