CREATE TABLE audit_provider_observations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    source text NOT NULL CHECK (source IN ('psi','crux','gsc','yandex_webmaster')),
    url text NOT NULL,
    device text NOT NULL CHECK (device IN ('mobile','desktop')),
    status text NOT NULL DEFAULT 'running',
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    evidence jsonb
);

CREATE INDEX audit_provider_history ON audit_provider_observations(project_id,id DESC);
CREATE INDEX audit_provider_budget ON audit_provider_observations(created_at);
CREATE UNIQUE INDEX audit_provider_pending ON audit_provider_observations(project_id,source,url,device) WHERE status='running';
