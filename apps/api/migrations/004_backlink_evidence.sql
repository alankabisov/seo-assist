CREATE UNIQUE INDEX backlink_archive_evidence_identity ON backlink_verifications (source,domain,source_url,observed_at) WHERE source <> 'crawler';
CREATE INDEX backlink_verifications_host_checked ON backlink_verifications (source_host,checked_at DESC) WHERE checked_at IS NOT NULL;
CREATE INDEX backlink_verifications_pair ON backlink_verifications (domain,source_url,checked_at DESC);
