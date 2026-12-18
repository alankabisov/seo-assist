ALTER TABLE jobs ADD COLUMN source text;
UPDATE jobs SET source=CASE mode WHEN 'demo' THEN 'demo' ELSE 'legacy_xmlriver' END;
ALTER TABLE jobs ALTER COLUMN source SET NOT NULL;
ALTER TABLE jobs ADD CHECK (
  (mode='demo' AND source='demo') OR
  (mode='live' AND source IN ('legacy_xmlriver','public_search_api_yandex'))
);
-- Never replay a reservation approved for the old provider against a different service.
UPDATE jobs SET status='failed', finished_at=now(), error='Источник отключён. Запустите новый сбор.'
WHERE source='legacy_xmlriver' AND status IN ('queued','running');
CREATE INDEX job_source_history ON jobs (project_id, source, created_at DESC);
