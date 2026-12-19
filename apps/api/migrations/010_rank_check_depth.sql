ALTER TABLE jobs ADD COLUMN requested_depth smallint CHECK (requested_depth BETWEEN 1 AND 100);
UPDATE jobs SET requested_depth = 10 WHERE source = 'public_search_api_yandex';
