from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from fastapi import FastAPI
from agent.api.v1 import api_router
from agent.config import Settings, load_settings
from agent.helper.log import setup_simple_logger
from agent.runs.service import AgentHarness


def create_app(settings: Settings | None = None, harness: AgentHarness | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        config = settings or load_settings()
        setup_simple_logger(config.log_level)
        app.state.harness = harness or AgentHarness(config)
        yield

    app = FastAPI(title="OpsAgent Harness", version="1.3.0", lifespan=lifespan)
    app.include_router(api_router)

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "llm_provider": app.state.harness.settings.provider,
            "llm_model": app.state.harness.settings.model,
        }

    return app


app = create_app()
