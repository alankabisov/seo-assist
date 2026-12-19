CREATE TABLE link_monitors (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id),
    source_url text NOT NULL,
    source_host text NOT NULL,
    target_url text NOT NULL,
    interval_hours integer CHECK (interval_hours BETWEEN 1 AND 720),
    next_due timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, source_url, target_url)
);
CREATE INDEX link_monitor_due ON link_monitors(next_due) WHERE next_due IS NOT NULL;
ALTER TABLE backlink_verifications ADD COLUMN monitor_id bigint REFERENCES link_monitors;
ALTER TABLE backlink_verifications ADD COLUMN events jsonb NOT NULL DEFAULT '[]';
ALTER TABLE backlink_verifications ADD COLUMN crawl_details jsonb;
CREATE INDEX link_verification_history ON backlink_verifications(monitor_id,id DESC) WHERE monitor_id IS NOT NULL;
CREATE UNIQUE INDEX link_verification_pending ON backlink_verifications(monitor_id) WHERE monitor_id IS NOT NULL AND status IN ('queued','running');
CREATE INDEX link_verification_host_checked ON backlink_verifications(source_host,checked_at DESC) WHERE source='crawler';

CREATE TABLE link_opportunity_stages (
    project_id uuid NOT NULL REFERENCES projects(id),
    target text NOT NULL,
    donor text NOT NULL,
    stage text NOT NULL CHECK (stage IN ('discovered','shortlisted','planned','contacted','in_progress','link_placed','verified','rejected')),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id,target,donor)
);

CREATE TABLE internal_link_audits (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    result jsonb
);
CREATE UNIQUE INDEX internal_link_audit_pending ON internal_link_audits(project_id) WHERE status IN ('queued','running');
CREATE INDEX internal_link_audit_history ON internal_link_audits(project_id,id DESC);
