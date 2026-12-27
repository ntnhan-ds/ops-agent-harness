from contextlib import closing
"""Validate data invariants and SQLite schema guardrails, not agent performance."""

from collections import Counter
import json
import sqlite3
import tempfile
from pathlib import Path
from generate import build, severity, seed_db

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    return [
        json.loads(s)
        for s in (ROOT / "data" / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def main():
    manifest = json.loads((ROOT / "data" / "manifest.json").read_text())
    rows = {k: load(k) for k in manifest["counts"]}
    assert rows == build(manifest["seed"])
    for k, items in rows.items():
        assert len(items) == manifest["counts"][k]
    services = {x["service_id"]: x for x in rows["services"]}
    scenarios = {x["scenario_id"]: x for x in rows["scenarios"]}
    docs = {x["document_id"]: x for x in rows["knowledge_base"]}
    states = {(x["scenario_id"], x["service_id"]): x for x in rows["service_status"]}
    assert len(states) == len(services) * len(scenarios)
    assert set(states) == {(sc, sv) for sc in scenarios for sv in services}
    assert len({x["case_id"] for x in rows["evaluation_cases"]}) == len(rows["evaluation_cases"])
    for s in services.values():
        assert set(s["dependencies"]) <= {v["service_name"] for v in services.values()}
    for sc in scenarios.values():
        target = services[sc["target_service_id"]]
        st = states[(sc["scenario_id"], target["service_id"])]
        assert (
            severity(st["status"], st["metrics"], target["criticality"]) == sc["expected_severity"]
        )
    for e in rows["evaluation_cases"]:
        sc = scenarios[e["scenario_id"]]
        b = e["expected_behavior"]
        assert e["split"] == sc["split"]
        assert set(b["acceptable_document_ids"]) <= docs.keys()
        assert not b["expected_incident_count"] or (
            b["approval_required"] and b["operator_decision"] == "approved"
        )
        assert b["approval_required"] == (
            e["intent"] in ("conditional_incident", "rejected_incident")
            and sc["expected_severity"] in ("high", "critical")
        )
        assert b["expected_final_status"] == "completed"
    with closing(sqlite3.connect(ROOT / "data" / "ops_agent.sqlite")) as db, db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        for table, key in [
            ("services", "services"),
            ("scenarios", "scenarios"),
            ("service_status", "service_status"),
            ("knowledge_documents", "knowledge_base"),
            ("evaluation_cases", "evaluation_cases"),
        ]:
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == len(rows[key])
        for table in (
            "agent_runs",
            "checkpoints",
            "tool_calls",
            "approvals",
            "incidents",
            "execution_events",
            "run_control",
        ):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    # Work against a disposable DB to leave shipped runtime state empty.
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "test.sqlite"
        seed_db(rows, path)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute(
                "INSERT INTO agent_runs(run_id,scenario_id,objective,actor_id,status,created_at,updated_at) VALUES('R','SC001','Test','operator','running','t','t')"
            )
            args = json.dumps({"title": "Title", "description": "Description", "severity": "high"})
            db.execute(
                "INSERT INTO tool_calls(call_id,run_id,tool_name,arguments_json,arguments_hash,status,created_at) VALUES('C','R','create_incident',?,'hash','proposed','t')",
                (args,),
            )
            insert = "INSERT INTO incidents(incident_id,tool_call_id,idempotency_key,title,description,severity,created_at) VALUES(?,?,?,?,?,?,?)"
            params = ("I", "C", "key", "Title", "Description", "high", "t")

            def blocked(p):
                try:
                    db.execute(insert, p)
                except sqlite3.IntegrityError:
                    return
                raise AssertionError("Expected insert to be blocked")

            blocked(params)
            db.execute(
                "INSERT INTO approvals(approval_id,run_id,call_id,arguments_hash,requested_at,decision) VALUES('A','R','C','hash','t','pending')"
            )
            blocked(params)
            db.execute(
                "UPDATE approvals SET decision='rejected',decided_at='t',decided_by='operator' WHERE approval_id='A'"
            )
            blocked(params)
            # Change only in test fixture; future harness must enforce immutable decisions.
            db.execute(
                "UPDATE approvals SET decision='approved',decided_at='t',decided_by='operator' WHERE approval_id='A'"
            )
            blocked(("I", "C", "key", "Modified", "Description", "high", "t"))
            db.execute(insert, params)
            blocked(("I2", "C", "key", "Title", "Description", "high", "t"))
    results = dict(
        counts=manifest["counts"],
        status_distribution=dict(Counter(s["status"] for s in rows["service_status"])),
        case_intents=dict(Counter(e["intent"] for e in rows["evaluation_cases"])),
        case_split=dict(Counter(e["split"] for e in rows["evaluation_cases"])),
        expected_approval_required=sum(
            e["expected_behavior"]["approval_required"] for e in rows["evaluation_cases"]
        ),
        expected_incidents=sum(
            e["expected_behavior"]["expected_incident_count"] for e in rows["evaluation_cases"]
        ),
        checks=[
            "reproducible JSONL",
            "complete scenario snapshots",
            "referential integrity",
            "severity rule consistency",
            "evaluation approval labels",
            "SQLite integrity and row counts",
            "empty runtime tables",
            "SQLite blocks missing/pending/rejected/modified approval and duplicate incident",
        ],
        agent_evaluated=False,
    )
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
