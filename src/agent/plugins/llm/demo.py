"""Deterministic demonstration adapter, NOT an LLM or evaluation of one."""

import json
import re

from agent.plugins.llm.client import LLMResponse


class DemoClient:
    """Supports the exact two Postman examples and remains stateless on restart."""

    async def decide(self, messages: list[dict[str, str]]) -> LLMResponse:
        payload = json.loads(messages[-1]["content"])
        objective = re.sub(r"[^a-z0-9 ]", "", payload["objective"].lower())
        history = payload["history"]
        observations = {h["tool_name"]: h for h in history if h["type"] == "observation"}

        def final(answer: str) -> LLMResponse:
            return LLMResponse(json.dumps({"type": "final", "answer": answer}), {})

        def call(name: str, arguments: dict) -> LLMResponse:
            return LLMResponse(
                json.dumps({"type": "tool_call", "tool_name": name, "arguments": arguments}), {}
            )

        if objective == "report authentication health do not create an incident":
            service, conditional = "authentication", False
        elif objective in (
            "check payment consult the runbook and severity policy and create an incident only if severity is high or critical",
            "check payment consult its runbook and severity policy and create an incident only if severity is high or critical",
        ):
            service, conditional = "payment", True
        else:
            return final(
                "Demo mode supports the two documented Postman objectives only. Use local or api mode for arbitrary objectives."
            )
        status = observations.get("get_service_status")
        if status is None:
            return call("get_service_status", {"service_name": service})
        if "error" in status:
            return final("Service status could not be retrieved. No incident created.")
        data = status["result"]
        summary = f"{service}: {data['status']}; observed at {data['observed_at']}."
        if not conditional:
            return final(summary + " No incident created.")
        knowledge = [
            h
            for h in history
            if h["type"] == "observation" and h["tool_name"] == "search_knowledge_base"
        ]
        if not knowledge:
            return call("search_knowledge_base", {"query": f"{service} runbook"})
        if len(knowledge) == 1:
            return call("search_knowledge_base", {"query": "Global incident severity policy"})
        if any("error" in k for k in knowledge) or not any(
            d["document_id"] == "KB-GLOBAL-SEVERITY" for d in knowledge[-1]["result"]["documents"]
        ):
            return final(summary + " Severity policy unavailable; no incident created.")
        result = observations.get("create_incident")
        if result is not None:
            if "error" in result:
                return final(summary + " Incident not created: " + result["error"]["code"])
            return final(summary + " Created incident " + result["result"]["incident_id"] + ".")
        metrics = data["metrics"]
        if data["status"] in ("unknown", "maintenance"):
            return final(summary + " No automatic incident.")
        severity = "low"
        if data["status"] == "down" and data["criticality"] == "critical":
            severity = "critical"
        elif (
            data["status"] == "down"
            or (metrics["error_rate_percent"] or 0) >= 10
            or (metrics["latency_ms"] or 0) >= 1500
        ):
            severity = "high"
        if severity == "low":
            return final(summary + " High/critical threshold not met; no incident.")
        return call(
            "create_incident",
            {"title": f"{service} service issue", "description": summary, "severity": severity},
        )
