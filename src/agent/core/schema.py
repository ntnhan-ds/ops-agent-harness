from typing import Annotated, Any, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class ToolDecision(StrictModel):
    type: Literal["tool_call"]
    tool_name: ShortText
    arguments: dict[str, Any]


class FinalDecision(StrictModel):
    type: Literal["final"]
    answer: LongText


Decision = Annotated[ToolDecision | FinalDecision, Field(discriminator="type")]


class State(StrictModel):
    history: list[dict[str, Any]] = Field(default_factory=list)
    pending_call_id: str | None = None


class StartRequest(StrictModel):
    objective: LongText
    scenario_id: Annotated[str, StringConstraints(pattern=r"^SC[0-9]{3}$")] = "SC001"
    read_only: bool = False
    defer_execution: bool = False


class ApprovalRequest(StrictModel):
    decision: Literal["approved", "rejected"]
