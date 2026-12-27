from fastapi import APIRouter
from agent.tools.registry import REGISTRY

router = APIRouter(prefix="/tools", tags=["tools"])


@router.get("")
def list_tools() -> list[dict]:
    return [
        {
            "name": t.name,
            "requires_approval": t.requires_approval,
            "input_schema": t.input_schema.model_json_schema(),
            "output_schema": t.output_schema.model_json_schema(),
        }
        for t in REGISTRY.values()
    ]
