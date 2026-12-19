CREATE TABLE backlink_releases (
    release_id text PRIMARY KEY,
    crawl_ids jsonb NOT NULL,
    period_start date,
    period_end date,
    index_url text NOT NULL,
    stats jsonb NOT NULL,
    manifest jsonb,
    manifest_error text,
    discovered_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE backlink_imports (
    generation uuid PRIMARY KEY,
    release_id text NOT NULL REFERENCES backlink_releases,
    kind text NOT NULL CHECK (kind IN ('domain','host')),
    phase text NOT NULL CHECK (phase IN ('topology','ranks')),
    status text NOT NULL CHECK (status IN ('running','published','failed','paused','purged')),
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    error text,
    vertices bigint,
    edges bigint,
    topology uuid REFERENCES backlink_imports(generation)
);

CREATE TABLE backlink_files (
    generation uuid NOT NULL REFERENCES backlink_imports,
    url text NOT NULL,
    role text NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    bytes bigint,
    downloaded bigint NOT NULL DEFAULT 0,
    records bigint NOT NULL DEFAULT 0,
    errors integer NOT NULL DEFAULT 0,
    sha256 text,
    metadata text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (generation,url)
);

CREATE TABLE backlink_publications (
    release_id text NOT NULL REFERENCES backlink_releases,
    kind text NOT NULL CHECK (kind IN ('domain','host')),
    topology uuid NOT NULL REFERENCES backlink_imports(generation),
    ranks uuid REFERENCES backlink_imports(generation),
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (release_id,kind)
);

CREATE TABLE backlink_control (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    paused boolean NOT NULL DEFAULT false,
    checked_at timestamptz,
    discovery_error text
);
INSERT INTO backlink_control DEFAULT VALUES;

CREATE TABLE backlink_verifications (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    domain text NOT NULL,
    source_url text NOT NULL,
    source_host text NOT NULL,
    source text NOT NULL DEFAULT 'crawler' CHECK (source IN ('crawler','common_crawl_wat','common_crawl_warc','webmaster_export')),
    observed_at timestamptz,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','present','not_observed','inaccessible','blocked','failed','reported')),
    evidence jsonb NOT NULL DEFAULT '[]',
    previous_id bigint REFERENCES backlink_verifications,
    queued_at timestamptz NOT NULL DEFAULT now(),
    checked_at timestamptz,
    http_status integer,
    error text
);
CREATE INDEX backlink_verifications_domain ON backlink_verifications(domain,id DESC);
CREATE INDEX backlink_verifications_queue ON backlink_verifications(id) WHERE status='queued';
