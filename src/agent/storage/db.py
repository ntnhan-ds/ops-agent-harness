import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from agent.core.errors import AgentError
from agent.core.schema import State


def uid() -> str:
    return uuid.uuid4().hex


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@contextmanager
def connect(path: Path, write: bool = False) -> Iterator[sqlite3.Connection]:
    if not path.is_file():
        raise AgentError("database_missing", "Seeded database does not exist")
    db = sqlite3.connect(path, timeout=2)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        if write:
            db.execute("BEGIN IMMEDIATE")
        else:
            db.execute("PRAGMA query_only=ON")
        yield db
        if write:
            db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def initialize(path: Path) -> None:
    with connect(path, True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS run_control (
            run_id TEXT PRIMARY KEY REFERENCES agent_runs(run_id),
            token_hash TEXT NOT NULL, deadline REAL NOT NULL,
            remaining REAL, approval_expires REAL, lease_id TEXT,
            lease_expires REAL, max_steps INTEGER NOT NULL, lease_window REAL NOT NULL,
            read_only INTEGER NOT NULL DEFAULT 0 CHECK(read_only IN (0,1))
        )""")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(run_control)")}
        if "read_only" not in columns:
            db.execute(
                "ALTER TABLE run_control ADD COLUMN read_only INTEGER NOT NULL DEFAULT 0 CHECK(read_only IN (0,1))"
            )
        db.execute("""CREATE TRIGGER IF NOT EXISTS incident_read_only_guard
            BEFORE INSERT ON incidents
            WHEN EXISTS (SELECT 1 FROM tool_calls t JOIN run_control c USING(run_id)
                         WHERE t.call_id=NEW.tool_call_id AND c.read_only=1)
            BEGIN SELECT RAISE(ABORT,'read-only run'); END""")


def event(
    db: sqlite3.Connection,
    run_id: str,
    kind: str,
    payload: dict[str, Any],
    call_id: str | None = None,
) -> None:
    db.execute(
        "INSERT INTO execution_events(run_id,call_id,event_type,payload_json,created_at) VALUES(?,?,?,?,?)",
        (run_id, call_id, kind, dump(payload), now()),
    )


def checkpoint(db: sqlite3.Connection, run_id: str, state: State) -> None:
    sequence = db.execute(
        "SELECT COALESCE(MAX(sequence),-1)+1 FROM checkpoints WHERE run_id=?", (run_id,)
    ).fetchone()[0]
    db.execute(
        "INSERT INTO checkpoints VALUES(?,?,?,?,?)",
        (uid(), run_id, sequence, state.model_dump_json(), now()),
    )
    db.execute(
        "UPDATE agent_runs SET updated_at=?,revision=revision+1 WHERE run_id=?", (now(), run_id)
    )


def read_state(db: sqlite3.Connection, run_id: str) -> State:
    row = db.execute(
        "SELECT state_json FROM checkpoints WHERE run_id=? ORDER BY sequence DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    if row is None:
        raise AgentError("missing_checkpoint", "State checkpoint not found")
    return State.model_validate_json(row[0])


def run_row(db: sqlite3.Connection, run_id: str) -> sqlite3.Row:
    row = db.execute(
        "SELECT r.*,c.deadline,c.remaining,c.approval_expires,c.lease_id,c.lease_expires,c.max_steps,c.lease_window,c.read_only FROM agent_runs r JOIN run_control c USING(run_id) WHERE run_id=?",
        (run_id,),
    ).fetchone()
    if row is None:
        raise AgentError("not_found", "Run not found")
    return row


def require_lease(db: sqlite3.Connection, run_id: str, lease: str) -> sqlite3.Row:
    row = run_row(db, run_id)
    if row["lease_id"] != lease or (row["lease_expires"] or 0) < time.time():
        raise AgentError("lease_lost", "Run execution lease expired")
    db.execute(
        "UPDATE run_control SET lease_expires=? WHERE run_id=? AND lease_id=?",
        (
            min(max(row["deadline"], time.time()) + 5, time.time() + row["lease_window"]),
            run_id,
            lease,
        ),
    )
    return row
