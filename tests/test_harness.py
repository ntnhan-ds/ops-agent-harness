import asyncio
import json
import sqlite3
import time

import pytest
from agent.core.errors import AgentError
from agent.core.schema import StartRequest
from agent.runs.service import AgentHarness
from agent.runs import repository as repo
from agent.storage.db import connect, read_state

STATUS = {
    "type": "tool_call",
    "tool_name": "get_service_status",
    "arguments": {"service_name": "authentication"},
}
SEARCH = {
    "type": "tool_call",
    "tool_name": "search_knowledge_base",
    "arguments": {"query": "authentication degradation runbook"},
}
INCIDENT = {
    "type": "tool_call",
    "tool_name": "create_incident",
    "arguments": {
        "title": "Authentication outage",
        "description": "Observed status down",
        "severity": "critical",
    },
}
FINAL = {"type": "final", "answer": "Reported outcome."}


def run(coro):
    return asyncio.run(coro)


def start(h, objective="Check authentication; create incident if severe."):
    return run(h.start(StartRequest(objective=objective, scenario_id="SC002")))


def events(h, r, kind):
    return [e for e in repo.trace(h.path, r["run_id"]) if e["event_type"] == kind]


def incident_count(h, r):
    with connect(h.path) as db:
        return db.execute(
            "SELECT COUNT(*) FROM incidents i JOIN tool_calls t ON t.call_id=i.tool_call_id WHERE t.run_id=?",
            (r["run_id"],),
        ).fetchone()[0]


def test_final_without_tool(config, scripted):
    h = AgentHarness(config, scripted(FINAL))
    r = start(h, "Say hello")
    assert r["status"] == "completed" and r["tool_calls"] == 0


def test_single_tool(config, scripted):
    llm = scripted(STATUS, FINAL)
    h = AgentHarness(config, llm)
    r = start(h, "Check authentication")
    assert r["status"] == "completed" and r["step_count"] == 2
    payload = json.loads(llm.messages[1][1]["content"])
    assert payload["history"][-1]["result"]["status"] == "down"
    assert "expected_severity" not in llm.messages[1][1]["content"]


def test_approval_resume_restart(config, scripted):
    h = AgentHarness(config, scripted(STATUS, SEARCH, INCIDENT))
    r = start(h)
    assert r["status"] == "waiting_approval"
    assert incident_count(h, r) == 0
    with connect(h.path) as db:
        state = read_state(db, r["run_id"])
        assert state.pending_call_id == r["approval"]["tool_call_id"]
    resumed = AgentHarness(config, scripted(FINAL))
    a = run(resumed.approve(r["run_id"], r["run_token"], r["approval"]["approval_id"], "approved"))
    assert a["status"] == "completed"
    assert incident_count(h, r) == 1
    assert a["step_count"] == 4
    assert events(h, r, "approval_approved")
    assert events(h, r, "tool_result")[-1]["payload"]["result"]["status"] == "created"


def test_reject(config, scripted):
    h = AgentHarness(config, scripted(INCIDENT, FINAL))
    r = start(h)
    a = run(h.approve(r["run_id"], r["run_token"], r["approval"]["approval_id"], "rejected"))
    assert a["status"] == "completed" and incident_count(h, r) == 0


def test_rejected_call_cannot_repropose(config, scripted):
    h = AgentHarness(config, scripted(INCIDENT, INCIDENT, FINAL))
    r = start(h)
    a = run(h.approve(r["run_id"], r["run_token"], r["approval"]["approval_id"], "rejected"))
    assert a["status"] == "completed" and incident_count(h, r) == 0
    assert events(h, r, "decision_rejected")[-1]["payload"]["code"] == "incident_already_requested"


def test_repeat_approval_idempotent(config, scripted):
    h = AgentHarness(config, scripted(INCIDENT, FINAL))
    r = start(h)
    for _ in range(2):
        a = run(h.approve(r["run_id"], r["run_token"], r["approval"]["approval_id"], "approved"))
        assert a["status"] == "completed"
    assert incident_count(h, r) == 1


def test_wrong_token(config, scripted):
    h = AgentHarness(config, scripted(INCIDENT))
    r = start(h)
    with pytest.raises(AgentError) as error:
        run(h.approve(r["run_id"], "wrong", r["approval"]["approval_id"], "approved"))
    assert error.value.code == "unauthorized"
    assert incident_count(h, r) == 0


def test_conflicting_decision(config, scripted):
    h = AgentHarness(config, scripted(INCIDENT, FINAL))
    r = start(h)
    run(h.approve(r["run_id"], r["run_token"], r["approval"]["approval_id"], "rejected"))
    with pytest.raises(AgentError, match="immutable"):
        run(h.approve(r["run_id"], r["run_token"], r["approval"]["approval_id"], "approved"))


def test_changed_arguments(config, scripted):
    h = AgentHarness(config, scripted(INCIDENT))
    r = start(h)
    with connect(h.path, True) as db:
        db.execute(
            "UPDATE tool_calls SET arguments_json=? WHERE call_id=?",
            (
                json.dumps({"title": "changed", "description": "x", "severity": "high"}),
                r["approval"]["tool_call_id"],
            ),
        )
    a = run(h.approve(r["run_id"], r["run_token"], r["approval"]["approval_id"], "approved"))
    assert a["status"] == "failed" and incident_count(h, r) == 0


def test_db_blocks_unapproved_insert(config, scripted):
    h = AgentHarness(config, scripted(INCIDENT))
    r = start(h)
    with pytest.raises(sqlite3.IntegrityError), connect(h.path, True) as db:
        db.execute(
            "INSERT INTO incidents(incident_id,tool_call_id,idempotency_key,title,description,severity,created_at) VALUES('I',?,'K','x','x','high','t')",
            (r["approval"]["tool_call_id"],),
        )


def test_expired_approval(config, scripted):
    h = AgentHarness(config, scripted(INCIDENT))
    r = start(h)
    with connect(h.path, True) as db:
        db.execute(
            "UPDATE run_control SET approval_expires=? WHERE run_id=?",
            (time.time() - 1, r["run_id"]),
        )
    a = run(h.approve(r["run_id"], r["run_token"], r["approval"]["approval_id"], "approved"))
    assert a["status"] == "failed" and incident_count(h, r) == 0


def test_waiting_resume_does_not_execute(config, scripted):
    h = AgentHarness(config, scripted(INCIDENT))
    r = start(h)
    a = run(h.resume(r["run_id"], r["run_token"]))
    assert a["status"] == "waiting_approval" and incident_count(h, r) == 0


@pytest.mark.parametrize(
    "bad,code",
    [
        ("not json", "malformed_llm_response"),
        ({"type": "final", "answer": "x", "extra": 3}, "malformed_llm_response"),
        ({"type": "tool_call", "tool_name": "delete_database", "arguments": {}}, "unknown_tool"),
        (
            {"type": "tool_call", "tool_name": "get_service_status", "arguments": {}},
            "invalid_tool_input",
        ),
    ],
)
def test_malformed_repair(config, scripted, bad, code):
    h = AgentHarness(config, scripted(bad, STATUS, FINAL))
    r = start(h)
    assert r["status"] == "completed" and r["step_count"] == 3
    assert events(h, r, "decision_rejected")[0]["payload"]["code"] == code


def test_step_limit(config, scripted):
    config.max_steps = 2
    h = AgentHarness(config, scripted(STATUS, STATUS, FINAL))
    r = start(h)
    assert r["status"] == "limit_reached" and r["step_count"] == 2


def test_malformed_limit(config, scripted):
    config.max_steps = 2
    h = AgentHarness(config, scripted("bad", "bad"))
    assert start(h)["error"]["code"] == "step_limit"


def test_llm_retry(config, scripted):
    h = AgentHarness(config, scripted(AgentError("transport", "temporary", True), FINAL))
    r = start(h)
    assert r["status"] == "completed" and len(events(h, r, "llm_retry")) == 1


def test_llm_permanent_failure(config, scripted):
    h = AgentHarness(config, scripted(AgentError("llm_http", "Unauthorized")))
    r = start(h)
    assert r["status"] == "failed" and not events(h, r, "llm_retry")


def test_tool_retry(config, scripted):
    count = 0
    h = AgentHarness(config, scripted(STATUS, FINAL))
    original = h.read_handler

    async def flaky(*args):
        nonlocal count
        count += 1
        if count == 1:
            raise AgentError("temporary", "Transient tool error", True)
        return await original(*args)

    h.read_handler = flaky
    r = start(h)
    assert r["status"] == "completed" and count == 2 and len(events(h, r, "tool_retry")) == 1


def test_tool_timeout(config, scripted):
    config.tool_timeout = 0.01

    async def hang(*args):
        await asyncio.sleep(1)

    h = AgentHarness(config, scripted(STATUS, FINAL), hang)
    r = start(h)
    assert r["status"] == "completed"
    assert events(h, r, "tool_result")[-1]["payload"]["error"]["code"] == "tool_timeout"
    assert len(events(h, r, "tool_retry")) == 1


def test_tool_bad_output(config, scripted):
    async def bad(*args):
        return {"not": "valid"}

    h = AgentHarness(config, scripted(STATUS, FINAL), bad)
    r = start(h)
    assert events(h, r, "tool_result")[-1]["payload"]["error"]["code"] == "invalid_tool_output"
    assert not events(h, r, "tool_retry")


def test_tool_permanent_error(config, scripted):
    async def fail(*args):
        raise AgentError("not_found", "permanent")

    h = AgentHarness(config, scripted(STATUS, FINAL), fail)
    r = start(h)
    assert events(h, r, "tool_result")[-1]["payload"]["error"]["code"] == "not_found"
    assert not events(h, r, "tool_retry")


def test_deadline(config, scripted):
    config.run_timeout = 0.03

    async def hang(*args):
        await asyncio.sleep(1)

    h = AgentHarness(config, scripted(STATUS, FINAL), hang)
    r = start(h)
    assert r["status"] == "limit_reached" and r["error"]["code"] == "deadline_exceeded"


def test_trace_contains_events(config, scripted):
    h = AgentHarness(config, scripted(STATUS, FINAL))
    r = start(h)
    trace = repo.trace(h.path, r["run_id"])
    assert trace[0]["event_type"] == "run_created"
    assert trace[-1]["event_type"] == "run_completed"
    assert events(h, r, "llm_usage")


def test_claim_conflict(config, scripted):
    h = AgentHarness(config, scripted(FINAL))
    run_id, token = repo.create_run(config, StartRequest(objective="Check"))
    lease = repo.claim(h.path, run_id)
    with pytest.raises(AgentError, match="already executing"):
        run(h.resume(run_id, token))
    repo.release(h.path, run_id, lease)
    assert run(h.resume(run_id, token))["status"] == "completed"


def test_approval_wait_excluded_from_budget(config, scripted):
    config.run_timeout = 0.4
    h = AgentHarness(config, scripted(INCIDENT, FINAL))
    r = start(h)
    time.sleep(0.45)
    a = run(h.approve(r["run_id"], r["run_token"], r["approval"]["approval_id"], "approved"))
    assert a["status"] == "completed" and incident_count(h, r) == 1


def test_token_cannot_access_another_run(config, scripted):
    h = AgentHarness(config, scripted(FINAL, INCIDENT))
    a = start(h)
    b = start(h)
    with pytest.raises(AgentError, match="capability"):
        run(h.approve(b["run_id"], a["run_token"], b["approval"]["approval_id"], "approved"))
    assert incident_count(h, b) == 0


def test_recover_expired_active_lease(config, scripted):
    h = AgentHarness(config, scripted(FINAL))
    run_id, token = repo.create_run(config, StartRequest(objective="Check"))
    repo.claim(h.path, run_id)
    with connect(h.path, True) as db:
        db.execute(
            "UPDATE run_control SET lease_expires=? WHERE run_id=?", (time.time() - 1, run_id)
        )
    assert run(h.resume(run_id, token))["status"] == "completed"


def test_duplicate_json_keys_rejected(config, scripted):
    bad = '{"type":"final","answer":"x","answer":"different"}'
    h = AgentHarness(config, scripted(bad, FINAL))
    r = start(h)
    assert r["status"] == "completed" and r["step_count"] == 2
    assert events(h, r, "decision_rejected")[0]["payload"]["code"] == "malformed_llm_response"
