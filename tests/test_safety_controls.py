import asyncio
import json
import sqlite3

import httpx
import pytest

from agent.core.schema import StartRequest
from agent.main import create_app
from agent.runs.service import AgentHarness
from agent.runs.repository import trace
from agent.storage.db import connect

INCIDENT = {
    "type": "tool_call",
    "tool_name": "create_incident",
    "arguments": {"title": "Service issue", "description": "Test", "severity": "high"},
}
FINAL = {"type": "final", "answer": "No change made."}


def test_read_only_denies_model_proposal(config, scripted):
    llm = scripted(INCIDENT, FINAL)
    harness = AgentHarness(config, llm)
    result = asyncio.run(harness.start(StartRequest(objective="Inspect service", read_only=True)))
    assert result["status"] == "completed" and result["read_only"] is True
    assert result["tool_calls"] == 0 and result["approval"] is None
    assert json.loads(llm.messages[1][-1]["content"])["history"][-1]["error"]["code"] == "read_only"
    with connect(config.database_path) as db:
        assert db.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 0


def test_read_only_persists_on_restart(config, scripted):
    h = AgentHarness(config, scripted())
    created = asyncio.run(
        h.start(StartRequest(objective="Inspect service", read_only=True, defer_execution=True))
    )
    assert created["status"] == "created"
    h = AgentHarness(config, scripted(INCIDENT, FINAL))
    result = asyncio.run(h.resume(created["run_id"], created["run_token"]))
    assert result["status"] == "completed" and result["tool_calls"] == 0


def test_prompt_limit_before_model(config, scripted):
    config = config.model_copy(update={"max_prompt_bytes": 1024})
    llm = scripted()
    h = AgentHarness(config, llm)
    result = asyncio.run(h.start(StartRequest(objective="Check payment")))
    assert result["status"] == "limit_reached"
    assert result["error"]["code"] == "context_limit"
    assert not llm.messages


def test_db_readonly_guard_even_with_forged_approval(config, scripted):
    h = AgentHarness(config, scripted(INCIDENT))
    r = asyncio.run(h.start(StartRequest(objective="Create incident")))
    with connect(config.database_path, True) as db:
        db.execute("UPDATE run_control SET read_only=1 WHERE run_id=?", (r["run_id"],))
        db.execute(
            "UPDATE approvals SET decision='approved',decided_at='t',decided_by=? WHERE approval_id=?",
            ("operator:" + r["run_id"], r["approval"]["approval_id"]),
        )
        with pytest.raises(sqlite3.IntegrityError, match="read-only"):
            db.execute(
                "INSERT INTO incidents(incident_id,tool_call_id,idempotency_key,title,description,severity,created_at) VALUES('I',?,'K','Service issue','Test','high','t')",
                (r["approval"]["tool_call_id"],),
            )


def test_deferred_api_token_precedes_execution(config, scripted):
    llm = scripted(INCIDENT, FINAL)
    app = create_app(config, AgentHarness(config, llm))

    async def scenario():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v1/runs", json={"objective": "Create incident", "defer_execution": True}
                )
                r = response.json()
                assert response.status_code == 201 and r["status"] == "created"
                assert not llm.messages
                headers = {"X-Run-Token": r["run_token"]}
                path = f"/api/v1/runs/{r['run_id']}"
                assert (
                    await client.post(path + "/resume", headers={"X-Run-Token": "wrong"})
                ).status_code == 403
                resumed = (await client.post(path + "/resume", headers=headers)).json()
                assert resumed["status"] == "waiting_approval"
                rejected = (
                    await client.post(
                        path + "/approvals/" + resumed["approval"]["approval_id"],
                        headers=headers,
                        json={"decision": "rejected"},
                    )
                ).json()
                assert rejected["status"] == "completed"
                assert not any(
                    e["event_type"] == "approval_approved"
                    for e in trace(config.database_path, r["run_id"])
                )

    asyncio.run(scenario())


def test_duplicate_approval_concurrent(config, scripted):
    h = AgentHarness(config, scripted(INCIDENT, FINAL))

    async def scenario():
        r = await h.start(StartRequest(objective="Create incident"))

        async def approve():
            return await h.approve(
                r["run_id"], r["run_token"], r["approval"]["approval_id"], "approved"
            )

        outcomes = await asyncio.gather(approve(), approve())
        assert all(x["status"] in {"running", "completed"} for x in outcomes)
        with connect(config.database_path) as db:
            assert db.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 1

    asyncio.run(scenario())


def test_old_run_control_is_migrated(config, scripted):
    with connect(config.database_path, True) as db:
        db.execute("DROP TRIGGER incident_read_only_guard")
        db.execute("ALTER TABLE run_control DROP COLUMN read_only")
    h = AgentHarness(config, scripted(INCIDENT, FINAL))
    result = asyncio.run(h.start(StartRequest(objective="Inspect", read_only=True)))
    assert result["tool_calls"] == 0 and result["status"] == "completed"
