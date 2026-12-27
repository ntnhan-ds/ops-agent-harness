PRAGMA foreign_keys = ON;
CREATE TABLE services (
 service_id TEXT PRIMARY KEY, service_name TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL,
 description TEXT NOT NULL, criticality TEXT NOT NULL CHECK(criticality IN ('critical','high','medium')),
 owner_team TEXT NOT NULL
);
CREATE TABLE service_dependencies (
 service_id TEXT NOT NULL REFERENCES services(service_id),
 dependency_id TEXT NOT NULL REFERENCES services(service_id),
 PRIMARY KEY(service_id,dependency_id), CHECK(service_id<>dependency_id)
);
CREATE TABLE scenarios (
 scenario_id TEXT PRIMARY KEY, name TEXT NOT NULL, issue_type TEXT NOT NULL,
 target_service_id TEXT NOT NULL REFERENCES services(service_id),
 difficulty TEXT NOT NULL CHECK(difficulty IN ('easy','medium','hard'))
);
CREATE TABLE service_status (
 scenario_id TEXT NOT NULL REFERENCES scenarios(scenario_id),
 service_id TEXT NOT NULL REFERENCES services(service_id),
 status TEXT NOT NULL CHECK(status IN ('healthy','degraded','down','maintenance','unknown')),
 latency_ms INTEGER CHECK(latency_ms>=0),
 error_rate_percent REAL CHECK(error_rate_percent BETWEEN 0 AND 100),
 cpu_percent REAL CHECK(cpu_percent BETWEEN 0 AND 100),
 memory_percent REAL CHECK(memory_percent BETWEEN 0 AND 100),
 requests_per_minute INTEGER CHECK(requests_per_minute>=0),
 health_checks_json TEXT NOT NULL CHECK(json_valid(health_checks_json)),
 active_alerts_json TEXT NOT NULL CHECK(json_valid(active_alerts_json)),
 observed_at TEXT NOT NULL,
 PRIMARY KEY(scenario_id,service_id),
 CHECK(status NOT IN ('unknown','maintenance') OR (latency_ms IS NULL AND error_rate_percent IS NULL))
);
CREATE TABLE knowledge_documents (
 document_id TEXT PRIMARY KEY, service_id TEXT REFERENCES services(service_id),
 category TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL,
 tags_json TEXT NOT NULL CHECK(json_valid(tags_json)), version TEXT NOT NULL
);
CREATE INDEX ix_kb_service ON knowledge_documents(service_id);
CREATE TABLE evaluation_cases (
 case_id TEXT PRIMARY KEY, scenario_id TEXT NOT NULL REFERENCES scenarios(scenario_id),
 objective TEXT NOT NULL, difficulty TEXT NOT NULL, split TEXT NOT NULL CHECK(split IN ('dev','test')),
 expected_behavior_json TEXT NOT NULL CHECK(json_valid(expected_behavior_json))
);
-- Runtime schema: deliberately empty; these tables are used by the future harness.
CREATE TABLE agent_runs (
 run_id TEXT PRIMARY KEY, scenario_id TEXT NOT NULL REFERENCES scenarios(scenario_id),
 objective TEXT NOT NULL, actor_id TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('created','running','waiting_approval','completed','failed','limit_reached')),
 step_count INTEGER NOT NULL DEFAULT 0 CHECK(step_count>=0), revision INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deadline_at TEXT, final_response TEXT, error_json TEXT
);
CREATE TABLE checkpoints (
 checkpoint_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES agent_runs(run_id),
 sequence INTEGER NOT NULL, state_json TEXT NOT NULL CHECK(json_valid(state_json)),
 created_at TEXT NOT NULL, UNIQUE(run_id,sequence)
);
CREATE TABLE tool_calls (
 call_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES agent_runs(run_id),
 tool_name TEXT NOT NULL CHECK(tool_name IN ('get_service_status','search_knowledge_base','create_incident')),
 arguments_json TEXT NOT NULL CHECK(json_valid(arguments_json)),
 arguments_hash TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('proposed','waiting_approval','running','succeeded','failed','rejected')),
 result_json TEXT, error_json TEXT, created_at TEXT NOT NULL, finished_at TEXT,
 UNIQUE(call_id,run_id,arguments_hash)
);
CREATE TABLE approvals (
 approval_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, call_id TEXT NOT NULL UNIQUE,
 arguments_hash TEXT NOT NULL, requested_at TEXT NOT NULL,
 decision TEXT NOT NULL CHECK(decision IN ('pending','approved','rejected','expired')),
 decided_at TEXT, decided_by TEXT,
 FOREIGN KEY(call_id,run_id,arguments_hash) REFERENCES tool_calls(call_id,run_id,arguments_hash),
 CHECK((decision='pending' AND decided_at IS NULL AND decided_by IS NULL) OR
       (decision!='pending' AND decided_at IS NOT NULL AND decided_by IS NOT NULL))
);
CREATE TABLE incidents (
 incident_id TEXT PRIMARY KEY, tool_call_id TEXT NOT NULL UNIQUE REFERENCES tool_calls(call_id),
 idempotency_key TEXT NOT NULL UNIQUE, title TEXT NOT NULL, description TEXT NOT NULL,
 severity TEXT NOT NULL CHECK(severity IN ('low','medium','high','critical')),
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved')),
 created_at TEXT NOT NULL
);
CREATE TABLE execution_events (
 event_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES agent_runs(run_id),
 call_id TEXT REFERENCES tool_calls(call_id), event_type TEXT NOT NULL,
 payload_json TEXT NOT NULL CHECK(json_valid(payload_json)), created_at TEXT NOT NULL
);
CREATE INDEX ix_calls_run ON tool_calls(run_id);
CREATE INDEX ix_events_run ON execution_events(run_id,event_id);
CREATE TRIGGER incident_requires_approval BEFORE INSERT ON incidents
BEGIN
 SELECT CASE WHEN NOT EXISTS (
 SELECT 1 FROM tool_calls t JOIN approvals a ON a.call_id=t.call_id
 JOIN agent_runs r ON r.run_id=t.run_id
 WHERE t.call_id=NEW.tool_call_id AND t.tool_name='create_incident'
 AND a.decision='approved' AND a.decided_by=r.actor_id
 AND a.arguments_hash=t.arguments_hash
 AND json_extract(t.arguments_json,'$.title')=NEW.title
 AND json_extract(t.arguments_json,'$.description')=NEW.description
 AND json_extract(t.arguments_json,'$.severity')=NEW.severity
 ) THEN RAISE(ABORT,'incident requires matching approval') END;
END;

-- Runtime ownership, deadline and lease. Kept separate from published dataset.
CREATE TABLE run_control (
 run_id TEXT PRIMARY KEY REFERENCES agent_runs(run_id),
 token_hash TEXT NOT NULL, deadline REAL NOT NULL,
 remaining REAL, approval_expires REAL, lease_id TEXT,
 lease_expires REAL, max_steps INTEGER NOT NULL, lease_window REAL NOT NULL,
 read_only INTEGER NOT NULL DEFAULT 0 CHECK(read_only IN (0,1))
);

CREATE TRIGGER incident_read_only_guard BEFORE INSERT ON incidents
WHEN EXISTS (SELECT 1 FROM tool_calls t JOIN run_control c USING(run_id)
             WHERE t.call_id=NEW.tool_call_id AND c.read_only=1)
BEGIN SELECT RAISE(ABORT,'read-only run'); END;
