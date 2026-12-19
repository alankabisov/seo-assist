-- Keep old IDs and their dependent records; list only the current profile.
ALTER TABLE projects ADD COLUMN canonical_id uuid REFERENCES projects(id);

WITH profiles AS (
    SELECT id, first_value(id) OVER (
        PARTITION BY domain, engine, region, device ORDER BY created_at DESC, id DESC
    ) AS current_id
    FROM projects
)
UPDATE projects p SET canonical_id = profiles.current_id
FROM profiles WHERE p.id = profiles.id AND p.id <> profiles.current_id;

-- Keep the current list first, then fill up to the existing limit from older lists.
-- Any remaining phrases stay in the old records and their run snapshots.
UPDATE projects p SET keywords = coalesce((
    SELECT jsonb_agg(keyword ORDER BY is_old, created_at DESC, id DESC, position)
    FROM (
        SELECT * FROM (
            SELECT DISTINCT ON (keyword) keyword, k.position, src.id, src.created_at, src.id <> p.id AS is_old
            FROM projects src CROSS JOIN LATERAL jsonb_array_elements_text(src.keywords) WITH ORDINALITY AS k(keyword, position)
            WHERE src.id = p.id OR src.canonical_id = p.id
            ORDER BY keyword, is_old, src.created_at DESC, src.id DESC, k.position
        ) unique_keywords
        ORDER BY is_old, created_at DESC, id DESC, position LIMIT 100
    ) chosen
), '[]'::jsonb)
WHERE EXISTS (SELECT 1 FROM projects old WHERE old.canonical_id = p.id);

CREATE UNIQUE INDEX project_profiles_unique ON projects(domain, engine, region, device) WHERE canonical_id IS NULL;
CREATE INDEX project_profiles_history ON projects(canonical_id) WHERE canonical_id IS NOT NULL;
