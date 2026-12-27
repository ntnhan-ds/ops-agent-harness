import hmac
import json
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

from agent.config import Settings
from agent.core.errors import AgentError
from agent.core.schema import StartRequest, State
from agent.storage.db import (
    checkpoint,
    connect,
    digest,
    dump,
    event,
    now,
    read_state,
    require_lease,
    run_row,
    uid,
)

TERMINAL = {"completed", "failed", "limit_reached"}


def create_run(settings: Settings, request: StartRequest) -> tuple[str, str]:
    run_id, token = uid(), secrets.token_urlsafe(32)
    with connect(settings.database_path, True) as db:
        if not db.execute(
            "SELECT 1 FROM scenarios WHERE scenario_id=?", (request.scenario_id,)
        ).fetchone():
            raise AgentError("invalid_scenario", "Scenario does not exist")
        db.execute(
            "INSERT INTO agent_runs(run_id,scenario_id,objective,actor_id,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (
                run_id,
                request.scenario_id,
                request.objective,
                "operator:" + run_id,
                "created",
                now(),
                now(),
            ),
        )
        db.execute(
            "INSERT INTO run_control(run_id,token_hash,deadline,max_steps,lease_window,read_only) VALUES(?,?,?,?,?,?)",
            (
                run_id,
                digest(token),
                time.time() + settings.run_timeout,
                settings.max_steps,
                max(settings.llm_timeout, settings.tool_timeout) + 10,
                int(request.read_only),
            ),
        )
        checkpoint(db, run_id, State())
        event(
            db,
            run_id,
            "run_created",
            {
                "scenario_id": request.scenario_id,
                "read_only": request.read_only,
                "deferred": request.defer_execution,
            },
        )
    return run_id, token


def authorize(path: Path, run_id: str, token: str | None) -> None:
    with connect(path) as db:
        row = db.execute("SELECT token_hash FROM run_control WHERE run_id=?", (run_id,)).fetchone()
    if row is None or token is None or not hmac.compare_digest(row[0], digest(token)):
        raise AgentError("unauthorized", "Invalid run ID or run capability token")


def claim(path: Path, run_id: str) -> str | None:
    with connect(path, True) as db:
        row = run_row(db, run_id)
        if row["status"] in TERMINAL or row["status"] == "waiting_approval":
            return None
        if row["lease_id"] and (row["lease_expires"] or 0) > time.time():
            raise AgentError("run_busy", "Run is already executing")
        lease = uid()
        # Lease survives process crashes; another worker can recover only after expiry.
        db.execute(
            "UPDATE run_control SET lease_id=?,lease_expires=? WHERE run_id=?",
            (
                lease,
                min(max(row["deadline"], time.time()) + 5, time.time() + row["lease_window"]),
                run_id,
            ),
        )
        db.execute(
            "UPDATE agent_runs SET status='running',updated_at=? WHERE run_id=?", (now(), run_id)
        )
        event(db, run_id, "run_claimed", {})
        return lease


def release(path: Path, run_id: str, lease: str) -> None:
    with connect(path, True) as db:
        db.execute(
            "UPDATE run_control SET lease_id=NULL,lease_expires=NULL WHERE run_id=? AND lease_id=?",
            (run_id, lease),
        )


def snapshot(path: Path, run_id: str) -> dict[str, Any]:
    with connect(path) as db:
        row = run_row(db, run_id)
        waiting = db.execute(
            """SELECT a.approval_id,a.decision,t.call_id,t.tool_name,t.arguments_json,t.arguments_hash
            FROM approvals a JOIN tool_calls t USING(call_id) WHERE a.run_id=? AND a.decision='pending'""",
            (run_id,),
        ).fetchone()
        count = db.execute("SELECT COUNT(*) FROM tool_calls WHERE run_id=?", (run_id,)).fetchone()[
            0
        ]
        pending = (
            None
            if waiting is None
            else {
                "approval_id": waiting["approval_id"],
                "tool_call_id": waiting["call_id"],
                "tool_name": waiting["tool_name"],
                "arguments": json.loads(waiting["arguments_json"]),
                "arguments_hash": waiting["arguments_hash"],
                "expires_at_epoch": row["approval_expires"],
            }
        )
        return {
            "run_id": run_id,
            "scenario_id": row["scenario_id"],
            "status": row["status"],
            "objective": row["objective"],
            "read_only": bool(row["read_only"]),
            "step_count": row["step_count"],
            "max_steps": row["max_steps"],
            "tool_calls": count,
            "approval": pending,
            "final_response": row["final_response"],
            "error": json.loads(row["error_json"]) if row["error_json"] else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }


def trace(path: Path, run_id: str) -> list[dict[str, Any]]:
    with connect(path) as db:
        run_row(db, run_id)
        return [
            {
                "event_id": r["event_id"],
                "call_id": r["call_id"],
                "event_type": r["event_type"],
                "payload": json.loads(r["payload_json"]),
                "created_at": r["created_at"],
            }
            for r in db.execute(
                "SELECT * FROM execution_events WHERE run_id=? ORDER BY event_id", (run_id,)
            )
        ]


def finish(
    db: sqlite3.Connection,
    run_id: str,
    lease: str,
    status: str,
    state: State,
    answer: str | None = None,
    error: dict | None = None,
) -> None:
    require_lease(db, run_id, lease)
    # A pending read/write never silently remains executable after terminal transition.
    if state.pending_call_id:
        db.execute(
            "UPDATE tool_calls SET status='failed',error_json=?,finished_at=? WHERE call_id=? AND status IN ('proposed','running')",
            (dump(error or {"code": "terminated"}), now(), state.pending_call_id),
        )
        state.pending_call_id = None
    db.execute(
        "UPDATE agent_runs SET status=?,final_response=?,error_json=?,updated_at=? WHERE run_id=?",
        (status, answer, dump(error) if error else None, now(), run_id),
    )
    checkpoint(db, run_id, state)
    event(db, run_id, "run_" + status, {"error": error} if error else {})


def settle_approval(path: Path, run_id: str, approval_id: str, decision: str) -> bool:
    with connect(path, True) as db:
        row = run_row(db, run_id)
        a = db.execute(
            "SELECT * FROM approvals WHERE approval_id=? AND run_id=?", (approval_id, run_id)
        ).fetchone()
        if a is None:
            raise AgentError("not_found", "Approval not found for run")
        if a["decision"] != "pending":
            if a["decision"] == decision:
                return False
            raise AgentError("approval_conflict", "Approval decision is immutable")
        if row["status"] != "waiting_approval":
            raise AgentError("approval_conflict", "Run is not awaiting approval")
        if row["lease_id"] and (row["lease_expires"] or 0) > time.time():
            raise AgentError("run_busy", "Approval request is still being committed; retry")
        state = read_state(db, run_id)
        if state.pending_call_id != a["call_id"]:
            raise AgentError("approval_conflict", "Approval does not match pending call")
        expired = time.time() >= (row["approval_expires"] or 0)
        chosen = "expired" if expired else decision
        db.execute(
            "UPDATE approvals SET decision=?,decided_at=?,decided_by=? WHERE approval_id=? AND decision='pending'",
            (chosen, now(), row["actor_id"], approval_id),
        )
        event(db, run_id, "approval_" + chosen, {"approval_id": approval_id}, a["call_id"])
        if chosen != "approved":
            db.execute(
                "UPDATE tool_calls SET status='rejected',finished_at=? WHERE call_id=?",
                (now(), a["call_id"]),
            )
            state.history.append(
                {
                    "type": "observation",
                    "tool_name": "create_incident",
                    "error": {"code": "approval_" + chosen, "message": "Incident was not created"},
                }
            )
            state.pending_call_id = None
        else:
            db.execute("UPDATE tool_calls SET status='proposed' WHERE call_id=?", (a["call_id"],))
        if expired:
            db.execute(
                "UPDATE agent_runs SET status='failed',error_json=? WHERE run_id=?",
                (dump({"code": "approval_expired", "message": "Approval expired"}), run_id),
            )
            event(db, run_id, "run_failed", {"error": {"code": "approval_expired"}})
        else:
            db.execute("UPDATE agent_runs SET status='running' WHERE run_id=?", (run_id,))
            db.execute(
                "UPDATE run_control SET deadline=?,remaining=NULL,approval_expires=NULL,lease_id=NULL,lease_expires=NULL WHERE run_id=?",
                (time.time() + max(0, row["remaining"] or 0), run_id),
            )
        checkpoint(db, run_id, state)
        return not expired
