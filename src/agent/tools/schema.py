from typing import Annotated, Literal
from pydantic import Field, StringConstraints

from agent.core.schema import StrictModel, ShortText, LongText


class StatusInput(StrictModel):
    service_name: ShortText


class SearchInput(StrictModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class IncidentInput(StrictModel):
    title: ShortText
    description: LongText
    severity: Literal["low", "medium", "high", "critical"]


class Metrics(StrictModel):
    latency_ms: int | None = Field(ge=0)
    error_rate_percent: float | None = Field(ge=0, le=100)
    cpu_percent: float | None = Field(ge=0, le=100)
    memory_percent: float | None = Field(ge=0, le=100)
    requests_per_minute: int | None = Field(ge=0)


class StatusOutput(StrictModel):
    service_name: str
    criticality: Literal["critical", "high", "medium"]
    status: Literal["healthy", "degraded", "down", "maintenance", "unknown"]
    metrics: Metrics
    health_checks: dict[str, str]
    active_alerts: list[str]
    observed_at: str


class Document(StrictModel):
    document_id: str
    title: str
    content: str
    category: str
    score: float


class SearchOutput(StrictModel):
    documents: list[Document]
    total_results: int = Field(ge=0)


class IncidentOutput(StrictModel):
    incident_id: str
    title: str
    severity: Literal["low", "medium", "high", "critical"]
    status: Literal["created"]
