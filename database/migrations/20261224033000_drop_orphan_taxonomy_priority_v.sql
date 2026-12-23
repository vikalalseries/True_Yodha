-- Drop orphan ad-hoc materialized view `public.taxonomy_priority_v` (360 kB).
-- Verified 2026-12-24: 0 callers across backend, frontend, migrations, views,
-- functions, and pg_stat_statements.

drop materialized view if exists public.taxonomy_priority_v;

notify pgrst, 'reload schema';
