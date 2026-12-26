-- Scenario Lab tables (the same statements run idempotently at start-up from backend/app/scenarios/schema.sql).
CREATE TABLE IF NOT EXISTS scn_scenarios (
    id SERIAL PRIMARY KEY,
    name VARCHAR(160) NOT NULL,
    owner_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    owner_name VARCHAR(50),
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    current_version INTEGER NOT NULL DEFAULT 1,          -- the version being edited (draft) or the one under review / approved
    approved_version INTEGER,                            -- the version real runs use
    category VARCHAR(80) NOT NULL DEFAULT '',
    tags JSONB NOT NULL DEFAULT '[]'::jsonb,
    priority VARCHAR(10) NOT NULL DEFAULT 'normal',
    lock_version INTEGER NOT NULL DEFAULT 1,             -- optimistic concurrency for edits
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS scn_scenarios_status ON scn_scenarios (status);

CREATE TABLE IF NOT EXISTS scn_versions (
    scenario_id INTEGER NOT NULL REFERENCES scn_scenarios(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    doc JSONB NOT NULL,
    sha256 CHAR(64) NOT NULL,                            -- of the canonical document: what exactly ran
    author_id INTEGER,
    author_name VARCHAR(50),
    note VARCHAR(500) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    frozen BOOLEAN NOT NULL DEFAULT FALSE,               -- set when submitted: a frozen version is never changed again
    PRIMARY KEY (scenario_id, version)
);

CREATE TABLE IF NOT EXISTS scn_events (                -- lifecycle and change history
    id BIGSERIAL PRIMARY KEY,
    scenario_id INTEGER NOT NULL REFERENCES scn_scenarios(id) ON DELETE CASCADE,
    action VARCHAR(30) NOT NULL,
    from_status VARCHAR(20),
    to_status VARCHAR(20),
    version INTEGER,
    user_id INTEGER,
    username VARCHAR(50),
    comment VARCHAR(2000) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS scn_events_scenario ON scn_events (scenario_id, id DESC);

CREATE TABLE IF NOT EXISTS scn_runs (
    id VARCHAR(32) PRIMARY KEY,                          -- execution id
    scenario_id INTEGER NOT NULL REFERENCES scn_scenarios(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    sha256 CHAR(64) NOT NULL,
    mode VARCHAR(12) NOT NULL,                           -- execute | dry_run
    status VARCHAR(16) NOT NULL DEFAULT 'queued',        -- queued | running | waiting | passed | failed | error | cancelled | timed_out
    params JSONB NOT NULL DEFAULT '{}'::jsonb,
    started_by INTEGER,
    started_by_name VARCHAR(50),
    idempotency_key VARCHAR(80),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    deadline TIMESTAMPTZ,
    cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
    worker VARCHAR(80),                                  -- the backend process that holds it
    heartbeat TIMESTAMPTZ,
    current_step INTEGER NOT NULL DEFAULT 0,
    summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    expected JSONB NOT NULL DEFAULT '[]'::jsonb,         -- the run-level assertion results
    error TEXT
);
CREATE INDEX IF NOT EXISTS scn_runs_scenario ON scn_runs (scenario_id, created_at DESC);
CREATE INDEX IF NOT EXISTS scn_runs_open ON scn_runs (status) WHERE status IN ('queued', 'running', 'waiting');
CREATE UNIQUE INDEX IF NOT EXISTS scn_runs_idem ON scn_runs (scenario_id, idempotency_key) WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS scn_run_steps (
    run_id VARCHAR(32) NOT NULL REFERENCES scn_runs(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    step_id VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    type VARCHAR(30) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',       -- pending | running | waiting | passed | failed | skipped | inconclusive | error | timed_out | cancelled
    attempts INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    duration_ms DOUBLE PRECISION,
    output JSONB,
    assertions JSONB NOT NULL DEFAULT '[]'::jsonb,
    error TEXT,
    decided_by VARCHAR(50),                              -- manual / approval steps: who decided
    note VARCHAR(2000),
    PRIMARY KEY (run_id, idx)
);

CREATE TABLE IF NOT EXISTS scn_settings (
    key VARCHAR(60) PRIMARY KEY,
    value JSONB NOT NULL
);
