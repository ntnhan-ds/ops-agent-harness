import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from agent.core.errors import AgentError
from agent.storage.db import connect, digest, dump, now, uid
from agent.tools.schema import IncidentInput


def get_service_status(path: Path, scenario_id: str, service_name: str) -> dict[str, Any]:
    name = re.sub(r"[ -]+", "_", service_name.lower().strip())
    if name.endswith("_service"):
        name = name[:-8]
    with connect(path) as db:
        row = db.execute(
            """SELECT s.service_name,s.criticality,x.* FROM services s JOIN service_status x USING(service_id)
            WHERE x.scenario_id=? AND s.service_name=?""",
            (scenario_id, name),
        ).fetchone()
        if row is None:
            raise AgentError("service_not_found", "Service not found in current environment")
        metrics = {
            k: row[k]
            for k in (
                "latency_ms",
                "error_rate_percent",
                "cpu_percent",
                "memory_percent",
                "requests_per_minute",
            )
        }
        return {
            "service_name": row["service_name"],
            "criticality": row["criticality"],
            "status": row["status"],
            "metrics": metrics,
            "health_checks": json.loads(row["health_checks_json"]),
            "active_alerts": json.loads(row["active_alerts_json"]),
            "observed_at": row["observed_at"],
        }


def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def search_knowledge_base(path: Path, query: str) -> dict[str, Any]:
    with connect(path) as db:
        rows = [
            dict(r)
            for r in db.execute(
                "SELECT document_id,title,content,category,tags_json FROM knowledge_documents"
            )
        ]
    tokens = [tokenize((r["title"] + " ") * 3 + r["content"] + " " + r["tags_json"]) for r in rows]
    counts = [Counter(t) for t in tokens]
    terms = set(tokenize(query))
    average = sum(map(len, tokens)) / max(1, len(tokens)) or 1
    df = {t: sum(t in c for c in counts) for t in terms}
    scored = []
    for row, words, c in zip(rows, tokens, counts):
        score = 0.0
        for t in terms:
            tf = c[t]
            if tf:
                idf = math.log(1 + (len(rows) - df[t] + 0.5) / (df[t] + 0.5))
                score += idf * tf * 2.5 / (tf + 1.5 * (0.25 + 0.75 * len(words) / average))
        if score > 0:
            scored.append(
                {
                    "document_id": row["document_id"],
                    "title": row["title"],
                    "content": row["content"],
                    "category": row["category"],
                    "score": round(score, 6),
                }
            )
    scored.sort(key=lambda d: (-d["score"], d["document_id"]))
    return {"documents": scored[:5], "total_results": len(scored)}


def create_incident(db: sqlite3.Connection, call_id: str, args: IncidentInput) -> dict[str, Any]:
    # Tất cả side effect và checkpoint được commit trong cùng transaction.
    row = db.execute(
        """SELECT t.arguments_json,t.arguments_hash,t.run_id,t.status,a.decision,a.decided_by,r.actor_id
        FROM tool_calls t JOIN approvals a ON a.call_id=t.call_id JOIN agent_runs r ON r.run_id=t.run_id
        WHERE t.call_id=? AND t.tool_name='create_incident' AND a.arguments_hash=t.arguments_hash""",
        (call_id,),
    ).fetchone()
    canonical = dump(args.model_dump())
    if (
        row is None
        or row["decision"] != "approved"
        or row["decided_by"] != row["actor_id"]
        or row["arguments_hash"] != digest(canonical)
        or row["arguments_json"] != canonical
    ):
        raise AgentError("approval_required", "Exact tool arguments must be approved")
    existing = db.execute(
        "SELECT incident_id,title,severity FROM incidents WHERE tool_call_id=?", (call_id,)
    ).fetchone()
    if existing:
        return {**dict(existing), "status": "created"}
    if row["status"] != "proposed":
        raise AgentError("invalid_call_state", "Incident call is not executable")
    incident_id = "INC-" + uid()
    db.execute(
        "INSERT INTO incidents(incident_id,tool_call_id,idempotency_key,title,description,severity,created_at) VALUES(?,?,?,?,?,?,?)",
        (incident_id, call_id, digest(call_id), args.title, args.description, args.severity, now()),
    )
    return {
        "incident_id": incident_id,
        "title": args.title,
        "severity": args.severity,
        "status": "created",
    }
