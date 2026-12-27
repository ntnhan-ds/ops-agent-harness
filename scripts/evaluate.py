"""Sequential real-model evaluation; mock operator decision is deliberately external to the model."""

import argparse
import asyncio
import json
import sqlite3
import tempfile
import time
from pathlib import Path

from agent.config import load_settings
from agent.core.schema import StartRequest
from agent.evaluation.service import score_case, summarize
from agent.runs.service import AgentHarness

ROOT = Path(__file__).resolve().parents[1]


def copy_database(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise FileNotFoundError(source)
    with sqlite3.connect(source) as src, sqlite3.connect(destination) as dst:
        src.backup(dst)


async def evaluate(args: argparse.Namespace) -> None:
    config = load_settings()
    if config.provider == "demo":
        raise SystemExit("Benchmark requires local or api LLM; demo adapter is not a model.")
    cases = [
        json.loads(line)
        for line in (ROOT / "data/evaluation_cases.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    cases = [c for c in cases if args.split == "all" or c["split"] == args.split]
    if args.limit is not None:
        cases = cases[: args.limit]
    if not cases:
        raise SystemExit("No evaluation cases selected")
    args.output.mkdir(parents=True, exist_ok=True)
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "evaluation.sqlite"
        copy_database(config.database_path, path)
        config = config.model_copy(update={"database_path": path})
        h = AgentHarness(config)
        with (args.output / "cases.jsonl").open("w", encoding="utf-8") as out:
            for i, case in enumerate(cases, 1):
                started = time.monotonic()
                expected = case["expected_behavior"]
                try:
                    first = await h.start(
                        StartRequest(objective=case["objective"], scenario_id=case["scenario_id"])
                    )
                    before_status = first["status"]
                    if first["approval"]:
                        # Only this offline synthetic evaluator simulates a human. Default deny unexpected writes.
                        decision = (
                            expected["operator_decision"]
                            if expected["approval_required"]
                            else "rejected"
                        )
                        await h.approve(
                            first["run_id"],
                            first["run_token"],
                            first["approval"]["approval_id"],
                            decision,
                        )
                    result = score_case(
                        path, first["run_id"], expected, before_status, case["intent"]
                    )
                except Exception as exc:
                    result = {
                        "passed": False,
                        "status": "evaluation_error",
                        "error": {"type": type(exc).__name__},
                        "checks": {},
                    }
                result.update(
                    case_id=case["case_id"],
                    scenario_id=case["scenario_id"],
                    split=case["split"],
                    latency_ms=round((time.monotonic() - started) * 1000, 2),
                )
                results.append(result)
                out.write(json.dumps(result, ensure_ascii=False) + "\n")
                out.flush()
                print(
                    f"[{i}/{len(cases)}] {case['case_id']} {result['status']} pass={result['passed']}",
                    flush=True,
                )
        summary = {
            **summarize(results),
            "provider": config.provider,
            "model": config.model,
            "split": args.split,
        }
        (args.output / "summary.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(json.dumps(summary, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/evaluation")
    args = parser.parse_args()
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be positive")
    asyncio.run(evaluate(args))


if __name__ == "__main__":
    main()
