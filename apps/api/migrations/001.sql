CREATE TABLE IF NOT EXISTS projects (
  id uuid PRIMARY KEY, domain text NOT NULL,
  keywords jsonb NOT NULL, engine text NOT NULL, device text NOT NULL,
  region text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS jobs (
  id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id),
  mode text NOT NULL CHECK (mode IN ('demo','live')),
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed','cancelled')),
  requests integer NOT NULL CHECK (requests >= 0), keywords jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz,
  finished_at timestamptz, cancel_requested boolean NOT NULL DEFAULT false,
  error text, token uuid NOT NULL, UNIQUE (project_id, token)
);
CREATE INDEX IF NOT EXISTS job_queue ON jobs (status, created_at);
CREATE TABLE IF NOT EXISTS snapshots (
  job_id uuid NOT NULL REFERENCES jobs(id), keyword text NOT NULL,
  observed_at timestamptz NOT NULL DEFAULT now(), results jsonb, error text,
  PRIMARY KEY (job_id, keyword), CHECK ((results IS NULL) <> (error IS NULL))
);
