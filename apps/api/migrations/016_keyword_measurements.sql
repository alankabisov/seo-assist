ALTER TABLE jobs DROP CONSTRAINT jobs_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_check CHECK (
    (mode='demo' AND source='demo') OR
    (mode='live' AND source IN ('legacy_xmlriver','public_search_api_yandex','google_search_console'))
);
ALTER TABLE jobs ADD COLUMN measurement jsonb;
ALTER TABLE snapshots ADD COLUMN metrics jsonb;
