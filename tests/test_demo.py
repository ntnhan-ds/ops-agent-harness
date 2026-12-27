import asyncio
from agent.core.schema import StartRequest
from agent.runs.service import AgentHarness
from agent.storage.db import connect

OBJECTIVE = "Check Payment, consult the runbook and severity policy, and create an incident only if severity is high or critical."


def count(path):
    with connect(path) as db:
        return db.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]


def test_demo_read_only(config):
    h = AgentHarness(config.model_copy(update={"provider": "demo"}))
    r = asyncio.run(
        h.start(
            StartRequest(
                objective="Report authentication health, do not create an incident.",
                scenario_id="SC002",
            )
        )
    )
    assert r["status"] == "completed" and "down" in r["final_response"]
    assert count(h.path) == 0


def test_demo_approve(config):
    settings = config.model_copy(update={"provider": "demo"})
    h = AgentHarness(settings)
    r = asyncio.run(h.start(StartRequest(objective=OBJECTIVE, scenario_id="SC004")))
    assert r["status"] == "waiting_approval" and count(h.path) == 0
    h = AgentHarness(settings)
    out = asyncio.run(
        h.approve(r["run_id"], r["run_token"], r["approval"]["approval_id"], "approved")
    )
    assert out["status"] == "completed" and "INC-" in out["final_response"]
    assert count(h.path) == 1


def test_demo_reject(config):
    h = AgentHarness(config.model_copy(update={"provider": "demo"}))
    r = asyncio.run(h.start(StartRequest(objective=OBJECTIVE, scenario_id="SC004")))
    out = asyncio.run(
        h.approve(r["run_id"], r["run_token"], r["approval"]["approval_id"], "rejected")
    )
    assert out["status"] == "completed" and "not created" in out["final_response"]
    assert count(h.path) == 0


def test_nonfinite_json(config, scripted):
    h = AgentHarness(
        config,
        scripted(
            '{"type":"tool_call","tool_name":"get_service_status","arguments":{"service_name":NaN}}',
            {"type": "final", "answer": "recovered"},
        ),
    )
    r = asyncio.run(h.start(StartRequest(objective="Check status")))
    assert r["status"] == "completed" and r["step_count"] == 2 and r["tool_calls"] == 0
