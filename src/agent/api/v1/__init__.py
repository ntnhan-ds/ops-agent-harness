from fastapi import APIRouter
from agent.runs.router import router as runs_router
from agent.tools.router import router as tools_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(runs_router)
api_router.include_router(tools_router)
