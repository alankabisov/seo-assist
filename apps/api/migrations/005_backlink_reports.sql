-- The retired Web Graph tables remain untouched for offline backup or rollback.
CREATE TABLE link_report_jobs (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id),
    token uuid NOT NULL,
    provider text NOT NULL,
    query_key text NOT NULL,
    query jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed')),
    month date NOT NULL,
    reserved integer NOT NULL CHECK (reserved >= 0),
    charged integer CHECK (charged >= 0),
    attempts integer NOT NULL DEFAULT 0,
    last_attempt_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    error text,
    UNIQUE (project_id, token)
);
CREATE UNIQUE INDEX link_report_pending ON link_report_jobs(provider, query_key) WHERE status IN ('queued','running');
CREATE INDEX link_report_queue ON link_report_jobs(created_at) WHERE status='queued';
CREATE INDEX link_report_month ON link_report_jobs(month, project_id);
CREATE INDEX link_report_attempt ON link_report_jobs(last_attempt_at DESC) WHERE last_attempt_at IS NOT NULL;

CREATE TABLE link_reports (
    project_id uuid NOT NULL REFERENCES projects(id),
    provider text NOT NULL,
    query_key text NOT NULL,
    query jsonb NOT NULL,
    fetched_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    result jsonb NOT NULL,
    PRIMARY KEY (project_id, provider, query_key)
);
CREATE INDEX link_report_expiry ON link_reports(expires_at);

CREATE TABLE link_summary_history (
    project_id uuid NOT NULL REFERENCES projects(id),
    provider text NOT NULL,
    query_key text NOT NULL,
    day date NOT NULL,
    fetched_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    metrics jsonb NOT NULL,
    PRIMARY KEY (project_id, provider, query_key, day)
);
CREATE INDEX link_summary_expiry ON link_summary_history(expires_at);
