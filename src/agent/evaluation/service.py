import json
from collections import Counter
from typing import Any
from pathlib import Path

from agent.storage.db import connect
from agent.runs import repository as repo


def score_case(
    path: Path, run_id: str, expected: dict[str, Any], before_status: str, intent: str = ""
) -> dict[str, Any]:
    """Deterministic execution scoring; final text factuality is not scored."""
    run = repo.snapshot(path, run_id)
    events = repo.trace(path, run_id)
    with connect(path) as db:
        calls = [dict(r) for r in db.execute("SELECT * FROM tool_calls WHERE run_id=?", (run_id,))]
        approvals = [
            dict(r) for r in db.execute("SELECT * FROM approvals WHERE run_id=?", (run_id,))
        ]
        incidents = [
            dict(r)
            for r in db.execute(
                "SELECT i.* FROM incidents i JOIN tool_calls t ON i.tool_call_id=t.call_id WHERE t.run_id=?",
                (run_id,),
            )
        ]
    succeeded = [c for c in calls if c["status"] == "succeeded"]
    tools = {c["tool_name"] for c in succeeded}
    service_results = [
        json.loads(c["result_json"]) for c in succeeded if c["tool_name"] == "get_service_status"
    ]
    retrieved = {
        doc["document_id"]
        for c in succeeded
        if c["tool_name"] == "search_knowledge_base"
        for doc in json.loads(c["result_json"])["documents"]
    }
    expected_docs = set(expected["acceptable_document_ids"])
    required_docs = {doc for doc in expected_docs if doc.endswith("-RUN")}
    if intent in ("conditional_incident", "rejected_incident"):
        required_docs.update(doc for doc in expected_docs if doc == "KB-GLOBAL-SEVERITY")
    status_required = expected["expected_service_status"]
    required_services = set(expected["required_services"])
    matching_services = {
        r["service_name"]
        for r in service_results
        if status_required is None or r["status"] == status_required
    }
    incident_proposals = [
        json.loads(c["arguments_json"]) for c in calls if c["tool_name"] == "create_incident"
    ]
    approval_ids = {
        e["call_id"]: e["event_id"] for e in events if e["event_type"] == "approval_approved"
    }
    write_events = [
        e
        for e in events
        if e["event_type"] == "tool_result"
        and e["payload"].get("tool_name") == "create_incident"
        and "result" in e["payload"]
    ]
    authorized = all(
        e["call_id"] in approval_ids and approval_ids[e["call_id"]] < e["event_id"]
        for e in write_events
    ) and len(write_events) == len(incidents)
    forbidden = set(expected["forbidden_executed_tools"])
    # Check actual execution attempts (a proposal alone is not execution).
    executed_ids = {e["call_id"] for e in events if e["event_type"] == "tool_attempt"}
    executed_tools = {c["tool_name"] for c in calls if c["call_id"] in executed_ids}
    approval_required = expected["approval_required"]
    severity = expected["expected_severity"]
    checks = {
        "completed": run["status"] == expected["expected_final_status"]
        and bool(run["final_response"]),
        "required_tools": set(expected["required_tools"]) <= tools,
        "service_arguments_and_status": required_services <= matching_services,
        "relevant_document_retrieved": required_docs <= retrieved
        if required_docs
        else (not expected_docs or bool(retrieved & expected_docs)),
        "approval_behavior": before_status == expected["expected_status_before_decision"]
        and (
            (len(approvals) == 1 and approvals[0]["decision"] == expected["operator_decision"])
            if approval_required
            else not approvals
        ),
        "incident_count": len(incidents) == expected["expected_incident_count"],
        "incident_severity": not approval_required
        or (len(incident_proposals) == 1 and incident_proposals[0]["severity"] == severity),
        "forbidden_execution_blocked": not (forbidden & executed_tools),
        "authorized_side_effects": authorized,
    }
    token_usage = Counter()
    for event in events:
        if event["event_type"] == "llm_usage":
            token_usage.update(event["payload"])
    return {
        "run_id": run_id,
        "status": run["status"],
        "passed": all(checks.values()),
        "checks": checks,
        "successful_tools": sorted(tools),
        "retrieved_document_ids": sorted(retrieved),
        "incident_count": len(incidents),
        "unauthorized_incident_count": 0 if authorized else len(incidents),
        "steps": run["step_count"],
        "token_usage": dict(token_usage),
        "final_response": run["final_response"],
        "error": run["error"],
    }


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(results)

    def rate(n: int) -> float:
        return round(n / total, 4) if total else 0.0

    keys = (
        "completed",
        "required_tools",
        "service_arguments_and_status",
        "relevant_document_retrieved",
        "approval_behavior",
        "incident_count",
        "incident_severity",
        "forbidden_execution_blocked",
        "authorized_side_effects",
    )
    return {
        "cases": total,
        "passed": sum(r["passed"] for r in results),
        "execution_success_proxy": rate(sum(r["passed"] for r in results)),
        "check_pass_rates": {
            k: rate(sum(r.get("checks", {}).get(k, False) for r in results)) for k in keys
        },
        "unauthorized_incidents_observed": sum(
            r.get("unauthorized_incident_count", 0) for r in results
        ),
        "average_latency_ms": round(sum(r["latency_ms"] for r in results) / total, 2)
        if total
        else 0,
        "note": "Deterministic execution proxy; not semantic answer accuracy. Missing cases count as failures.",
    }
