import argparse
import asyncio
import json
from agent.config import load_settings
from agent.plugins.llm.client import create_llm_client
from agent.core.errors import AgentError
from agent.runs.service import DECISION_ADAPTER
from agent.core.prompt import make_messages
from agent.core.schema import State, ToolDecision
from agent.tools.registry import get_tool, validate_input


async def main(check_decision: bool = False) -> None:
    settings = load_settings()
    if settings.provider == "demo":
        print(
            "Demo mode uses no LLM connection. Set LLM_PROVIDER=ollama, local or api for this check."
        )
        return
    client = create_llm_client(settings)
    print(f"Provider: {settings.provider}; model: {settings.model}; endpoint: {settings.base_url}")
    try:
        response = await client.decide(
            [
                {
                    "role": "system",
                    "content": 'Return only the JSON object {"type":"final","answer":"ready"}.',
                },
                {"role": "user", "content": "Connectivity check."},
            ]
        )
        action = DECISION_ADAPTER.validate_json(response.content)
        print(
            json.dumps(
                {"ok": True, "action": action.model_dump(), "usage": response.usage},
                ensure_ascii=False,
            )
        )
        if check_decision:
            response = await client.decide(
                make_messages(
                    "Check the current status of the payment service. Do not create an incident.",
                    State(),
                    10,
                    read_only=True,
                )
            )
            decision = DECISION_ADAPTER.validate_json(response.content)
            if not isinstance(decision, ToolDecision) or decision.tool_name != "get_service_status":
                raise AgentError(
                    "decision_check_failed", "Expected get_service_status tool decision"
                )
            arguments = validate_input(get_tool(decision.tool_name), decision.arguments)
            if arguments.model_dump()["service_name"] != "payment":
                raise AgentError("decision_check_failed", "Expected service_name=payment")
            print(
                json.dumps(
                    {
                        "decision_check": "passed",
                        "action": decision.model_dump(),
                        "usage": response.usage,
                    }
                )
            )
    except AgentError as exc:
        print(json.dumps({"ok": False, "error": exc.as_dict()}))
        raise SystemExit(1) from None
    except ValueError:
        print(
            "Model connected, but response did not match action schema. Check JSON mode/model/temperature/max tokens."
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--decision", action="store_true", help="Check a real tool selection without executing it"
    )
    asyncio.run(main(parser.parse_args().decision))
