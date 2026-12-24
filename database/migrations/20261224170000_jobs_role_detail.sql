-- The skill and years a job states, for telling two jobs with one title apart.
-- Spec #82, step R1. Accenture writes "Must have skills : SAP ABAP ... Minimum 5
-- year(s)" in the text, under the title "Custom Software Engineer".
--
-- Alone in its migration: ADD COLUMN locks every read of `jobs` until commit, and
-- 20261224180000 rebuilds the search index for about 20 seconds.
--
-- Reverse: alter table public.jobs drop column role_detail;

begin;

set local lock_timeout = '5s';

alter table public.jobs add column if not exists role_detail text;
comment on column public.jobs.role_detail is
  'The must-have skill and years the job itself states, for telling two jobs with one title apart (#82). Stamped by the scraper; null when the job states none.';

commit;

notify pgrst, 'reload schema';
