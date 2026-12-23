-- The role door: the first screen after sign-in opens on live jobs for a role.
--
-- 1. partner_users.programme: the partner's own name for the programme a user
--    is on, sent (optionally) on POST /partner/v1/sso/session. The first screen
--    opens on the role that programme trains for (services/role_door).
--    Read by user_id, which no index led with.
--
-- 2. core_loop_events steps for what a person did on that screen:
--    upload_role     — a role picked (job_id is the role slug, or 'typed')
--    upload_job_open — "See the job" opened (job_id is the job)
--    upload_job_cv   — "Upload CV for this job" pressed (job_id is the job)
--    upload_browse leaves: "Browse jobs instead" is gone from the screen, and
--    no row ever carried it (checked 2026-12-23).
--
-- Additive except the dropped step, which has no rows. Reverse: drop the
-- column and index; re-add the 20261223170000 step list.

begin;

alter table public.partner_users add column if not exists programme text;

create index if not exists partner_users_user_id
    on public.partner_users (user_id)
    where user_id is not null;

alter table public.core_loop_events drop constraint if exists core_loop_events_step_check;
alter table public.core_loop_events add constraint core_loop_events_step_check check (step in (
    'card_tailor', 'panel_opened', 'panel_tailor',
    'editor_opened', 'mentor_opened', 'downloaded',
    'apply_asked', 'applied',
    'door_shown', 'door_paste', 'door_extension', 'door_fit', 'job_imported',
    'weave_ran', 'review_done',
    'upload_shown', 'upload_picker', 'upload_describe',
    'upload_role', 'upload_job_open', 'upload_job_cv',
    'room_opened'
));

notify pgrst, 'reload schema';

commit;
