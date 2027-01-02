CREATE TABLE IF NOT EXISTS requests (
    receipt_key text PRIMARY KEY,
    workflow_id text UNIQUE NOT NULL,
    source text NOT NULL,
    source_key text NOT NULL,
    requester text NOT NULL,
    objective text NOT NULL,
    category text,
    work_item_ref text NOT NULL,
    plan_draft jsonb,
    status text NOT NULL DEFAULT 'received',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS plans (
    run_id text NOT NULL REFERENCES requests(workflow_id),
    plan_version integer NOT NULL,
    plan jsonb NOT NULL,
    plan_digest text NOT NULL,
    origin text NOT NULL,
    acceptance_required boolean NOT NULL,
    accepted_at timestamptz,
    accepted_by text,
    acceptance_question_id text,
    PRIMARY KEY (run_id, plan_version)
);

CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id text PRIMARY KEY,
    run_id text NOT NULL REFERENCES requests(workflow_id),
    step_id text NOT NULL,
    kind text NOT NULL,
    digest text NOT NULL,
    uri text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, step_id, digest)
);

CREATE TABLE IF NOT EXISTS actions (
    action_id text PRIMARY KEY,
    run_id text NOT NULL REFERENCES requests(workflow_id),
    step_id text NOT NULL,
    descriptor jsonb NOT NULL,
    descriptor_digest text NOT NULL,
    state text NOT NULL,
    question_marker text UNIQUE NOT NULL,
    question_id text UNIQUE,
    expected_choice text NOT NULL DEFAULT 'Approve',
    destination jsonb,
    destination_digest text,
    execution_token text,
    execution_phase text,
    decision jsonb,
    attempts integer NOT NULL DEFAULT 0,
    result jsonb,
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE actions ADD COLUMN IF NOT EXISTS destination jsonb;
ALTER TABLE actions ADD COLUMN IF NOT EXISTS destination_digest text;
ALTER TABLE actions ADD COLUMN IF NOT EXISTS execution_token text;
ALTER TABLE actions ADD COLUMN IF NOT EXISTS execution_phase text;

CREATE TABLE IF NOT EXISTS execution_receipts (
    receipt_key text PRIMARY KEY,
    action_id text UNIQUE NOT NULL REFERENCES actions(action_id),
    remote_state text NOT NULL,
    details jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tuff_questions (
    question_id text PRIMARY KEY,
    question_marker text UNIQUE NOT NULL,
    task_id text NOT NULL,
    run_id text NOT NULL REFERENCES requests(workflow_id),
    purpose text NOT NULL,
    action_id text REFERENCES actions(action_id),
    question jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tuff_events (
    operation_key text PRIMARY KEY,
    run_id text NOT NULL REFERENCES requests(workflow_id),
    task_id text NOT NULL,
    body text NOT NULL,
    state text NOT NULL DEFAULT 'pending',
    comment_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS actions_run_idx ON actions (run_id);
CREATE INDEX IF NOT EXISTS artifacts_run_idx ON artifacts (run_id);
