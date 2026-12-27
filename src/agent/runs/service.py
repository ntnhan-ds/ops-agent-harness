import asyncio
import json
import sqlite3
import time
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import TypeAdapter, ValidationError

from agent.config import Settings
from agent.core.errors import AgentError, LimitReached
from agent.core.executor import execute_with_retry
from agent.core.prompt import make_messages
from agent.core.schema import Decision, FinalDecision, StartRequest, State, ToolDecision
from agent.helper.log import log_event
from agent.plugins.llm.client import LLMClient, LLMResponse, create_llm_client
from agent.runs import repository as repo
from agent.storage.db import (
    checkpoint,
    connect,
    digest,
    dump,
    event,
    initialize,
    now,
    read_state,
    require_lease,
    run_row,
    uid,
)
from agent.tools import implementations
from agent.tools.registry import get_tool, validate_input, validate_output
from agent.tools.schema import IncidentInput

DECISION_ADAPTER = TypeAdapter(Decision)
ReadHandler = Callable[[str, str, dict[str, Any]], Awaitable[Any]]


class AgentHarness:
    def __init__(
        self,
        settings: Settings,
        llm: LLMClient | None = None,
        read_handler: ReadHandler | None = None,
    ) -> None:
        self.settings = settings
        self.path = settings.database_path
        self.llm = llm if llm is not None else create_llm_client(settings)
        self.read_handler = read_handler or self.read_tool
        initialize(self.path)

    async def start(self, request: StartRequest) -> dict[str, Any]:
        run_id, token = repo.create_run(self.settings, request)
        result = (
            repo.snapshot(self.path, run_id)
            if request.defer_execution
            else await self.drive(run_id)
        )
        return {**result, "run_token": token}

    async def resume(self, run_id: str, token: str) -> dict[str, Any]:
        repo.authorize(self.path, run_id, token)
        return await self.drive(run_id)

    async def approve(
        self, run_id: str, token: str, approval_id: str, decision: str
    ) -> dict[str, Any]:
        repo.authorize(self.path, run_id, token)
        if decision not in ("approved", "rejected"):
            raise AgentError("invalid_decision", "Invalid operator decision")
        changed = repo.settle_approval(self.path, run_id, approval_id, decision)
        if changed:
            return await self.drive(run_id)
        return repo.snapshot(self.path, run_id)

    async def read_tool(self, tool_name: str, scenario_id: str, args: dict[str, Any]) -> Any:
        if tool_name == "get_service_status":
            return await asyncio.to_thread(
                implementations.get_service_status, self.path, scenario_id, args["service_name"]
            )
        if tool_name == "search_knowledge_base":
            return await asyncio.to_thread(
                implementations.search_knowledge_base, self.path, args["query"]
            )
        raise AgentError("permission_denied", "Write tools cannot use the read executor")

    def emit(
        self,
        run_id: str,
        lease: str,
        kind: str,
        payload: dict[str, Any],
        call_id: str | None = None,
    ) -> None:
        with connect(self.path, True) as db:
            require_lease(db, run_id, lease)
            event(db, run_id, kind, payload, call_id)
        log_event(kind, run_id=run_id, call_id=call_id)

    def reserve_step(self, run_id: str, lease: str) -> tuple[dict, State]:
        with connect(self.path, True) as db:
            row = require_lease(db, run_id, lease)
            if time.time() >= row["deadline"]:
                raise LimitReached("deadline_exceeded", "Execution deadline exceeded")
            state = read_state(db, run_id)
            if state.pending_call_id:
                return dict(row), state
            if row["step_count"] >= row["max_steps"]:
                raise LimitReached("step_limit", "Maximum LLM decision steps reached")
            db.execute("UPDATE agent_runs SET step_count=step_count+1 WHERE run_id=?", (run_id,))
            event(db, run_id, "llm_step", {"step": row["step_count"] + 1})
            return dict(row), state

    def note_error(self, run_id: str, lease: str, state: State, error: AgentError) -> None:
        with connect(self.path, True) as db:
            require_lease(db, run_id, lease)
            state.history.append({"type": "error", "error": error.as_dict()})
            checkpoint(db, run_id, state)
            event(db, run_id, "decision_rejected", error.as_dict())

    def propose(self, run_id: str, lease: str, state: State, decision: ToolDecision) -> bool:
        tool = get_tool(decision.tool_name)
        args = validate_input(tool, decision.arguments).model_dump(mode="json")
        canonical = dump(args)
        with connect(self.path, True) as db:
            row = require_lease(db, run_id, lease)
            if time.time() >= row["deadline"]:
                raise LimitReached("deadline_exceeded", "Execution deadline exceeded")
            if tool.requires_approval:
                if row["read_only"]:
                    raise AgentError("read_only", "This run explicitly forbids incident creation")
                # Scope demo: one incident action per run, including rejection.
                if db.execute(
                    "SELECT 1 FROM tool_calls WHERE run_id=? AND tool_name='create_incident'",
                    (run_id,),
                ).fetchone():
                    raise AgentError(
                        "incident_already_requested",
                        "An incident was already proposed in this run; do not propose again",
                    )
            call_id = uid()
            db.execute(
                "INSERT INTO tool_calls(call_id,run_id,tool_name,arguments_json,arguments_hash,status,created_at) VALUES(?,?,?,?,?,?,?)",
                (
                    call_id,
                    run_id,
                    tool.name,
                    canonical,
                    digest(canonical),
                    "waiting_approval" if tool.requires_approval else "proposed",
                    now(),
                ),
            )
            state.history.append(
                {"type": "tool_call", "call_id": call_id, "tool_name": tool.name, "arguments": args}
            )
            state.pending_call_id = call_id
            event(db, run_id, "tool_proposed", {"tool_name": tool.name, "arguments": args}, call_id)
            if tool.requires_approval:
                approval_id = uid()
                db.execute(
                    "INSERT INTO approvals(approval_id,run_id,call_id,arguments_hash,requested_at,decision) VALUES(?,?,?,?,?,'pending')",
                    (approval_id, run_id, call_id, digest(canonical), now()),
                )
                db.execute(
                    "UPDATE agent_runs SET status='waiting_approval' WHERE run_id=?", (run_id,)
                )
                db.execute(
                    "UPDATE run_control SET remaining=?,approval_expires=?,lease_id=NULL,lease_expires=NULL WHERE run_id=?",
                    (
                        max(0, row["deadline"] - time.time()),
                        time.time() + self.settings.approval_ttl,
                        run_id,
                    ),
                )
                event(
                    db,
                    run_id,
                    "approval_requested",
                    {"approval_id": approval_id, "arguments_hash": digest(canonical)},
                    call_id,
                )
            checkpoint(db, run_id, state)
            return tool.requires_approval

    def record_tool_result(
        self,
        db: sqlite3.Connection,
        run_id: str,
        state: State,
        call: dict,
        result: dict | None,
        error: AgentError | None,
    ) -> None:
        call_id = call["call_id"]
        db.execute(
            "UPDATE tool_calls SET status=?,result_json=?,error_json=?,finished_at=? WHERE call_id=?",
            (
                "failed" if error else "succeeded",
                dump(result) if result is not None else None,
                dump(error.as_dict()) if error else None,
                now(),
                call_id,
            ),
        )
        observation = {"type": "observation", "call_id": call_id, "tool_name": call["tool_name"]}
        observation.update({"error": error.as_dict()} if error else {"result": result})
        state.history.append(observation)
        state.pending_call_id = None
        checkpoint(db, run_id, state)
        event(db, run_id, "tool_result", observation, call_id)

    async def execute_pending(self, run_id: str, lease: str, state: State, row: dict) -> None:
        with connect(self.path) as db:
            raw = db.execute(
                "SELECT * FROM tool_calls WHERE call_id=? AND run_id=?",
                (state.pending_call_id, run_id),
            ).fetchone()
            if raw is None:
                raise AgentError("missing_call", "Pending tool call not found")
            call = dict(raw)
        if call["status"] != "proposed":
            raise AgentError("invalid_call_state", "Tool call is not ready")
        tool = get_tool(call["tool_name"])
        arguments = json.loads(call["arguments_json"])
        if digest(dump(arguments)) != call["arguments_hash"]:
            raise AgentError("arguments_changed", "Pending arguments were modified")
        parsed = validate_input(tool, arguments)
        if tool.requires_approval:
            # Không dùng retry/timeout thread cho write: transaction ngắn, kiểm tra deadline, atomic commit.
            with connect(self.path, True) as db:
                current = require_lease(db, run_id, lease)
                if current["read_only"]:
                    raise AgentError("read_only", "This run explicitly forbids incident creation")
                if time.time() >= current["deadline"]:
                    raise LimitReached("deadline_exceeded", "Execution deadline exceeded")
                event(db, run_id, "tool_attempt", {"attempt": 1}, call["call_id"])
                result = validate_output(
                    tool,
                    implementations.create_incident(
                        db, call["call_id"], IncidentInput.model_validate(parsed.model_dump())
                    ),
                )
                event(db, run_id, "tool_success", {"attempt": 1}, call["call_id"])
                if time.time() >= current["deadline"]:
                    raise LimitReached(
                        "deadline_exceeded", "Incident transaction exceeded deadline"
                    )
                self.record_tool_result(db, run_id, state, call, result, None)
            return

        async def operation() -> dict:
            raw_result = await self.read_handler(tool.name, row["scenario_id"], arguments)
            return validate_output(tool, raw_result)

        error = None
        result = None
        try:
            result = await execute_with_retry(
                operation,
                deadline=row["deadline"],
                timeout=self.settings.tool_timeout,
                retries=self.settings.tool_retries,
                kind="tool",
                on_event=lambda k, p: self.emit(run_id, lease, k, p, call["call_id"]),
            )
        except LimitReached:
            raise
        except AgentError as exc:
            error = exc
        with connect(self.path, True) as db:
            require_lease(db, run_id, lease)
            self.record_tool_result(db, run_id, state, call, result, error)

    async def decide(self, run_id: str, lease: str, row: dict, state: State) -> Decision:
        messages = make_messages(
            row["objective"],
            state,
            row["max_steps"] - row["step_count"],
            read_only=bool(row["read_only"]),
        )
        prompt_size = sum(len(message["content"].encode("utf-8")) for message in messages)
        if prompt_size > self.settings.max_prompt_bytes:
            raise LimitReached("context_limit", "Prompt byte budget exceeded; start a narrower run")
        response: LLMResponse = await execute_with_retry(
            lambda: self.llm.decide(messages),
            deadline=row["deadline"],
            timeout=self.settings.llm_timeout,
            retries=self.settings.llm_retries,
            kind="llm",
            on_event=lambda k, p: self.emit(run_id, lease, k, p),
        )
        self.emit(run_id, lease, "llm_usage", response.usage)
        try:
            # No eval, no arbitrary code, and no permissive extraction of embedded fragments.
            def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError("Duplicate JSON key")
                    result[key] = value
                return result

            def reject_constant(value: str) -> None:
                raise ValueError("Non-finite JSON number")

            return DECISION_ADAPTER.validate_python(
                json.loads(
                    response.content,
                    object_pairs_hook=unique_object,
                    parse_constant=reject_constant,
                )
            )
        except (ValidationError, ValueError, RecursionError) as exc:
            raise AgentError(
                "malformed_llm_response",
                "Return exactly one JSON object matching the action schema",
            ) from exc

    async def drive(self, run_id: str) -> dict[str, Any]:
        lease = repo.claim(self.path, run_id)
        if lease is None:
            return repo.snapshot(self.path, run_id)
        try:
            while True:
                row, state = self.reserve_step(run_id, lease)
                if state.pending_call_id:
                    await self.execute_pending(run_id, lease, state, row)
                    continue
                try:
                    decision = await self.decide(run_id, lease, row, state)
                    if isinstance(decision, FinalDecision):
                        with connect(self.path, True) as db:
                            if time.time() >= require_lease(db, run_id, lease)["deadline"]:
                                raise LimitReached(
                                    "deadline_exceeded", "Execution deadline exceeded"
                                )
                            repo.finish(
                                db, run_id, lease, "completed", state, answer=decision.answer
                            )
                        break
                    waiting = self.propose(run_id, lease, state, decision)
                    if waiting:
                        break
                except LimitReached:
                    raise
                except AgentError as exc:
                    if exc.code in {
                        "malformed_llm_response",
                        "unknown_tool",
                        "invalid_tool_input",
                        "incident_already_requested",
                        "read_only",
                    }:
                        self.note_error(run_id, lease, state, exc)
                        continue
                    raise
        except (LimitReached, AgentError) as exc:
            if exc.code == "lease_lost":
                raise
            with connect(self.path, True) as db:
                state = read_state(db, run_id)
                repo.finish(
                    db,
                    run_id,
                    lease,
                    "limit_reached" if isinstance(exc, LimitReached) else "failed",
                    state,
                    error=exc.as_dict(),
                )
        except Exception as exc:
            log_event("run_internal_error", run_id=run_id, error_type=type(exc).__name__)
            # Do not leak exception details or credentials in the API.
            with connect(self.path, True) as db:
                state = read_state(db, run_id)
                repo.finish(
                    db,
                    run_id,
                    lease,
                    "failed",
                    state,
                    error={
                        "code": "internal_error",
                        "message": "Execution failed; inspect server diagnostics",
                    },
                )
        finally:
            repo.release(self.path, run_id, lease)
        return repo.snapshot(self.path, run_id)
