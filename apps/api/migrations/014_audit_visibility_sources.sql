ALTER TABLE audit_provider_observations
    DROP CONSTRAINT audit_provider_observations_source_check,
    ADD CONSTRAINT audit_provider_observations_source_check
        CHECK (source IN ('psi','crux','gsc','yandex_webmaster','yandex_visibility','ahrefs_dr'));
