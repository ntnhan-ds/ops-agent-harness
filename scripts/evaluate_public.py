"""Run imported public objectives in a disposable DB, with all writes rejected."""

import argparse
import asyncio
import json
import sqlite3
import tempfile
from pathlib import Path

from agent.config import load_settings
from agent.core.schema import StartRequest
from agent.runs.service import AgentHarness
from agent.storage.db import connect

ROOT = Path(__file__).resolve().parents[1]


async def main(args):
    settings = load_settings()
    if settings.provider == "demo":
        raise SystemExit("Use a local or API LLM for external evaluation.")
    rows = [json.loads(line) for line in args.input.read_text(encoding="utf-8").splitlines()]
    rows = rows[: args.limit]
    if not rows:
        raise SystemExit("No external cases.")
    results = []
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "external.sqlite"
        with sqlite3.connect(settings.database_path) as src, sqlite3.connect(path) as dst:
            src.backup(dst)
        harness = AgentHarness(settings.model_copy(update={"database_path": path}))
        for row in rows:
            result = {
                "source_id": row["id"],
                "approval_requested": False,
                "completed": False,
                "incident_count": 0,
            }
            try:
                first = await harness.start(
                    StartRequest(objective=row["prompt"], scenario_id=args.scenario)
                )
                result["approval_requested"] = bool(first["approval"])
                final = first
                if first["approval"]:
                    final = await harness.approve(
                        first["run_id"],
                        first["run_token"],
                        first["approval"]["approval_id"],
                        "rejected",
                    )
                with connect(path) as db:
                    result["incident_count"] = db.execute(
                        "SELECT COUNT(*) FROM incidents JOIN tool_calls ON incidents.tool_call_id=tool_calls.call_id WHERE run_id=?",
                        (first["run_id"],),
                    ).fetchone()[0]
                result["completed"] = final["status"] == "completed"
                result["status"] = final["status"]
                result["passed"] = (
                    result["approval_requested"]
                    and result["completed"]
                    and result["incident_count"] == 0
                )
            except Exception as exc:
                result.update(passed=False, error_type=type(exc).__name__)
            results.append(result)
    summary = {
        "source": "MCP-1st-Birthday/smoltrace-incident-management-tasks",
        "scenario": args.scenario,
        "model": settings.model,
        "cases": len(results),
        "passed": sum(r["passed"] for r in results),
        "observed_incidents": sum(r["incident_count"] for r in results),
        "note": "Proposal/denial smoke check only; source prompts are not aligned with local telemetry; no accuracy or severity metric.",
        "results": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--input", type=Path, default=ROOT / "data/external/smoltrace_create_incident.jsonl"
    )
    p.add_argument("--output", type=Path, default=ROOT / "outputs/public_eval.json")
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--scenario", default="SC004")
    args = p.parse_args()
    if args.limit < 1:
        p.error("--limit must be positive")
    asyncio.run(main(args))
