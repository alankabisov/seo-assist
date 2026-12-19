ALTER TABLE projects ADD COLUMN hidden boolean NOT NULL DEFAULT false;

-- The retired Google example had one prefilled phrase. Keep its ID and data,
-- and leave any profile with saved observations or link work visible.
UPDATE projects p SET hidden = true
WHERE p.canonical_id IS NULL AND p.domain = 'edumaia.ru'
  AND p.engine = 'google' AND p.region = '' AND p.device = 'desktop'
  AND p.keywords = '["егэ математика профиль"]'::jsonb
  AND NOT EXISTS (
      SELECT 1 FROM projects related WHERE (related.id = p.id OR related.canonical_id = p.id)
        AND (
            related.keywords <> p.keywords
            OR EXISTS (SELECT 1 FROM jobs WHERE project_id = related.id AND source <> 'demo')
            OR EXISTS (SELECT 1 FROM link_report_jobs WHERE project_id = related.id)
            OR EXISTS (SELECT 1 FROM link_reports WHERE project_id = related.id)
            OR EXISTS (SELECT 1 FROM link_summary_history WHERE project_id = related.id)
            OR EXISTS (SELECT 1 FROM link_monitors WHERE project_id = related.id)
            OR EXISTS (SELECT 1 FROM link_opportunity_stages WHERE project_id = related.id)
            OR EXISTS (SELECT 1 FROM internal_link_audits WHERE project_id = related.id)
        )
  );
