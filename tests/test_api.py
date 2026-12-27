import asyncio
import httpx
from agent.main import create_app
from agent.runs.service import AgentHarness


def test_api_full_flow(config, scripted):
    llm = scripted(
        {
            "type": "tool_call",
            "tool_name": "create_incident",
            "arguments": {"title": "Issue", "description": "Test", "severity": "high"},
        },
        {"type": "final", "answer": "Incident created."},
    )
    app = create_app(config, AgentHarness(config, llm))

    async def scenario():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (await client.get("/health")).status_code == 200
                assert len((await client.get("/api/v1/tools")).json()) == 3
                assert (
                    await client.post("/api/v1/runs", json={"objective": ""})
                ).status_code == 422
                assert (
                    await client.post(
                        "/api/v1/runs", json={"objective": "x", "scenario_id": "SC999"}
                    )
                ).status_code == 422
                response = await client.post(
                    "/api/v1/runs", json={"objective": "Create incident", "scenario_id": "SC002"}
                )
                assert response.status_code == 201
                run = response.json()
                assert run["status"] == "waiting_approval"
                path = "/api/v1/runs/" + run["run_id"]
                headers = {"X-Run-Token": run["run_token"]}
                assert (await client.get(path, headers={"X-Run-Token": "bad"})).status_code == 403
                assert (await client.get(path, headers=headers)).status_code == 200
                response = await client.post(
                    path + "/approvals/" + run["approval"]["approval_id"],
                    headers=headers,
                    json={"decision": "approved"},
                )
                assert response.json()["status"] == "completed"
                assert (await client.get(path + "/trace", headers=headers)).json()["events"]

    asyncio.run(scenario())
