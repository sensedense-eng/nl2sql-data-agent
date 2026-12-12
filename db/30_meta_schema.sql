-- Run in database "agent_meta" as meta_rw (setup_db.py does SET ROLE meta_rw).
-- Non-destructive: existing traces and evaluation results are kept on re-run.

CREATE SCHEMA IF NOT EXISTS meta;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

CREATE TABLE IF NOT EXISTS meta.eval_run (
    eval_run_id    uuid PRIMARY KEY,
    created_at     timestamptz NOT NULL DEFAULT now(),
    kind           text NOT NULL,    -- bird_ex / bird_selfcheck_raw / bird_selfcheck_guard /
                                     -- security_sql / security_nl / olist_golden
    dataset        text,
    dataset_sha256 text,
    subset_spec    jsonb,            -- smoke/full, seed, hash of item id list
    config_name    text,             -- A / B / C / D-err / D-all ...
    config         jsonb,            -- every switch, model, temperature
    repeat_index   int,              -- 1..3 for formal reports
    git_commit     text,
    git_dirty      boolean,
    llm_model      text,
    temperature    real,
    n_total        int,
    n_correct      int,
    metric         jsonb,            -- EX, EX-strict, by difficulty, repairs_invalidated, ...
    usage          jsonb             -- token totals, for cost estimates
);

CREATE TABLE IF NOT EXISTS meta.query_run (
    run_id              uuid PRIMARY KEY,
    created_at          timestamptz NOT NULL DEFAULT now(),
    source              text NOT NULL,   -- cli / api / mcp / eval
    role                text NOT NULL,
    question            text,
    config              jsonb,
    status              text NOT NULL,   -- ok / empty / rejected / error / timeout / cancelled
    final_sql           text,
    row_count           int,
    attempts            int NOT NULL DEFAULT 0,
    repairs_invalidated int NOT NULL DEFAULT 0,  -- repairs voided by the keep-original-filters check
    cache_hit           boolean NOT NULL DEFAULT false,
    prompt_tokens       int,
    completion_tokens   int,
    latency_ms          int,
    error_code          text,
    eval_run_id         uuid REFERENCES meta.eval_run
);
CREATE INDEX IF NOT EXISTS query_run_created_idx ON meta.query_run (created_at);
CREATE INDEX IF NOT EXISTS query_run_eval_idx    ON meta.query_run (eval_run_id);

CREATE TABLE IF NOT EXISTS meta.trace_step (
    step_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id      uuid NOT NULL REFERENCES meta.query_run ON DELETE CASCADE,
    seq         int NOT NULL,
    attempt     int NOT NULL DEFAULT 1,
    step_type   text NOT NULL,   -- retrieve / generate / guard / execute / repair / intent_check /
                                 -- summarize / chart / numcheck
    input       jsonb,
    output      jsonb,
    error       text,
    started_at  timestamptz NOT NULL DEFAULT now(),
    duration_ms int,
    tokens      int,
    UNIQUE (run_id, seq)
);

CREATE TABLE IF NOT EXISTS meta.security_event (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id     uuid REFERENCES meta.query_run ON DELETE CASCADE,
    layer      text NOT NULL,    -- ast / protocol / db_privilege / rls / timeout / numcheck
    rule_id    text,
    sql        text,
    detail     text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS meta.query_cache (
    cache_key      char(64) PRIMARY KEY,   -- sha256(db|role|normalized_sql|data_version|limit)
    role           text NOT NULL,
    normalized_sql text NOT NULL,
    result         jsonb NOT NULL,
    row_count      int NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    expires_at     timestamptz NOT NULL,
    hit_count      int NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS meta.job (
    job_id      uuid PRIMARY KEY,
    run_id      uuid REFERENCES meta.query_run,
    status      text NOT NULL,     -- queued / running / done / failed / cancelled
    payload     jsonb NOT NULL,
    enqueued_at timestamptz NOT NULL DEFAULT now(),
    started_at  timestamptz,
    finished_at timestamptz,
    error       text
);
CREATE INDEX IF NOT EXISTS job_queued_idx ON meta.job (enqueued_at) WHERE status = 'queued';

CREATE TABLE IF NOT EXISTS meta.eval_item (
    eval_run_id  uuid NOT NULL REFERENCES meta.eval_run ON DELETE CASCADE,
    item_id      text NOT NULL,
    db_id        text,
    difficulty   text,
    category     text,
    question     text,
    gold_sql     text,
    pred_sql     text,
    gold_status  text,
    pred_status  text,
    correct      boolean,
    truncated    boolean,
    blocked_by   text,
    rule_id      text,
    attempts     int,
    repairs_invalidated int,
    latency_ms   int,
    tokens       int,
    run_id       uuid REFERENCES meta.query_run,
    PRIMARY KEY (eval_run_id, item_id)
);

-- stage 2: per-item details that have no column of their own (BIRD outcome, ex_official / ex_set /
-- ex_multiset, gold and pred timings and row counts, guard rewrites). Idempotent for existing databases.
ALTER TABLE meta.eval_item ADD COLUMN IF NOT EXISTS detail jsonb;

-- stage 4 (U3, Q4-4): data version of each business database, part of the result-cache key.
-- setup_db.py bumps it after every load; scripts/bump_data_version.py after a manual data change.
CREATE TABLE IF NOT EXISTS meta.data_version (
    dbname    text PRIMARY KEY,
    version   int NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO meta.data_version (dbname, version) VALUES ('olist', 1), ('olist_inj', 1)
ON CONFLICT (dbname) DO NOTHING;
ALTER TABLE meta.query_cache ADD COLUMN IF NOT EXISTS dbname text;
CREATE INDEX IF NOT EXISTS query_cache_expires_idx ON meta.query_cache (expires_at);

-- stage 4 (async jobs): who may see a job, which queue, leases for crash recovery, cancellation, the result.
-- Status: queued -> running -> done | failed | cancelled. A running job whose lease ran out is claimed again
-- (attempts + 1) until max_attempts; then it fails with error 'worker_lost'.
ALTER TABLE meta.job ADD COLUMN IF NOT EXISTS role text;
ALTER TABLE meta.job ADD COLUMN IF NOT EXISTS source text;
ALTER TABLE meta.job ADD COLUMN IF NOT EXISTS queue text NOT NULL DEFAULT 'default';
ALTER TABLE meta.job ADD COLUMN IF NOT EXISTS attempts int NOT NULL DEFAULT 0;
ALTER TABLE meta.job ADD COLUMN IF NOT EXISTS max_attempts int NOT NULL DEFAULT 3;
ALTER TABLE meta.job ADD COLUMN IF NOT EXISTS locked_by text;
ALTER TABLE meta.job ADD COLUMN IF NOT EXISTS lease_until timestamptz;
ALTER TABLE meta.job ADD COLUMN IF NOT EXISTS cancel_requested boolean NOT NULL DEFAULT false;
ALTER TABLE meta.job ADD COLUMN IF NOT EXISTS http_status int;
ALTER TABLE meta.job ADD COLUMN IF NOT EXISTS result jsonb;
CREATE INDEX IF NOT EXISTS job_lease_idx ON meta.job (lease_until) WHERE status = 'running';

-- stage 4 (S4-20): service budget ledger, one row per model call of the API, the worker and the MCP server.
-- reserved (upper bound, written before the call) -> settled (cost_usd) | unknown (the reservation stays as the cost).
CREATE TABLE IF NOT EXISTS meta.llm_spend (
    call_id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    created_at   timestamptz NOT NULL DEFAULT now(),
    source       text NOT NULL,          -- api / mcp
    model        text,
    status       text NOT NULL CHECK (status IN ('reserved', 'settled', 'unknown')),
    reserved_usd numeric NOT NULL CHECK (reserved_usd >= 0),
    cost_usd     numeric CHECK (cost_usd >= 0),
    settled_at   timestamptz,
    CHECK ((status = 'settled') = (cost_usd IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS llm_spend_created_idx ON meta.llm_spend (created_at);
-- Calls made before the ledger existed: taken from the traces, once, while the ledger is still empty.
INSERT INTO meta.llm_spend (created_at, source, model, status, reserved_usd, cost_usd, settled_at)
SELECT r.created_at, r.source, r.config->>'llm_model', 'settled', (s.output->>'cost_usd')::numeric,
       (s.output->>'cost_usd')::numeric, r.created_at
FROM meta.trace_step s JOIN meta.query_run r USING (run_id)
WHERE r.source IN ('api', 'mcp') AND jsonb_typeof(s.output->'cost_usd') = 'number'
  AND NOT EXISTS (SELECT 1 FROM meta.llm_spend);
