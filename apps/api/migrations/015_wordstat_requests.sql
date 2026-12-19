CREATE TABLE wordstat_requests (
    token uuid PRIMARY KEY,
    reserved_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX wordstat_requests_reserved_at_idx ON wordstat_requests (reserved_at);
