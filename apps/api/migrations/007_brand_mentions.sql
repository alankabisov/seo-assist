-- Brand mention checks reuse the bounded local crawl queue, not the paid search queue.
ALTER TABLE internal_link_audits ADD COLUMN kind text NOT NULL DEFAULT 'internal' CHECK (kind IN ('internal','mentions'));
ALTER TABLE internal_link_audits ADD COLUMN brand text;
ALTER TABLE internal_link_audits ADD CHECK ((kind='mentions') = (brand IS NOT NULL));
DROP INDEX internal_link_audit_pending;
CREATE UNIQUE INDEX link_crawl_pending ON internal_link_audits(project_id,kind) WHERE status IN ('queued','running');
CREATE INDEX link_crawl_latest ON internal_link_audits(project_id,kind,id DESC);
