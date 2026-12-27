from typing import Annotated
from fastapi import APIRouter, Header, HTTPException, Request

from agent.core.errors import AgentError
from agent.core.schema import ApprovalRequest, StartRequest
from agent.runs import repository as repo

router = APIRouter(prefix="/runs", tags=["runs"])
Token = Annotated[str, Header(alias="X-Run-Token")]


def api_error(exc: AgentError) -> HTTPException:
    status = {
        "unauthorized": 403,
        "not_found": 404,
        "invalid_scenario": 422,
        "approval_conflict": 409,
        "run_busy": 409,
        "lease_lost": 409,
    }.get(exc.code, 500)
    return HTTPException(status, detail=exc.as_dict())


@router.post("", status_code=201)
async def start(body: StartRequest, request: Request) -> dict:
    try:
        return await request.app.state.harness.start(body)
    except AgentError as exc:
        raise api_error(exc) from exc


@router.get("/{run_id}")
async def get_run(run_id: str, request: Request, token: Token) -> dict:
    path = request.app.state.harness.path
    try:
        repo.authorize(path, run_id, token)
        return repo.snapshot(path, run_id)
    except AgentError as exc:
        raise api_error(exc) from exc


@router.get("/{run_id}/trace")
async def get_trace(run_id: str, request: Request, token: Token) -> dict:
    path = request.app.state.harness.path
    try:
        repo.authorize(path, run_id, token)
        return {"run_id": run_id, "events": repo.trace(path, run_id)}
    except AgentError as exc:
        raise api_error(exc) from exc


@router.post("/{run_id}/approvals/{approval_id}")
async def approve(
    run_id: str, approval_id: str, body: ApprovalRequest, request: Request, token: Token
) -> dict:
    try:
        return await request.app.state.harness.approve(run_id, token, approval_id, body.decision)
    except AgentError as exc:
        raise api_error(exc) from exc


@router.post("/{run_id}/resume")
async def resume(run_id: str, request: Request, token: Token) -> dict:
    try:
        return await request.app.state.harness.resume(run_id, token)
    except AgentError as exc:
        raise api_error(exc) from exc
