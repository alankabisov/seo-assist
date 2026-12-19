CREATE TABLE site_audit_schedules (
    project_id uuid PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    interval_hours integer NOT NULL CHECK (interval_hours BETWEEN 24 AND 720),
    next_due timestamptz NOT NULL
);

CREATE INDEX site_audit_schedule_due ON site_audit_schedules(next_due);
