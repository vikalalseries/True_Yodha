-- A closed listing tells the people who acted on it, and only them.
--
-- Shivam, 2026-12-22: "If we have realized that the job has closed ... let the
-- users know that this job has closed rather than keep on asking them."
--
-- What `private.poof_closed_listing` (20260914120000) did on every close:
--   * pinged every user with a `user_job_matches` row: 5,143 "X is gone" rows in
--     30 days, 32 of them on a job the person had saved, 14 on one they tailored.
--     The rest were auto-matches the person never opened, each one telling them
--     "Next time, finish the CV and apply", and burying the bell's real rows.
--   * DELETEd `job_apply_intents` for the job: the record that someone clicked
--     Apply while the listing was live went with it (leading number, loop reach).
--
-- Now:
--   * Recipients are the people who acted: saved it (still `saved`), tailored a
--     CV for it, or clicked Apply. An application that moved past `saved` is a
--     record of its own and gets no ping, as before.
--   * The copy states the fact, "{Role} at {Company} closed", and the row opens
--     roles like it that are still open: `/market?cluster=<role_domain>`, the one
--     "similar roles" URL (frontend/lib/jobs/similar-roles.ts). The bell shows
--     the time, so the title carries no date.
--   * Apply clicks stay. `listing_closed_at` is stamped on them instead, and the
--     "did you submit?" read (`get_pending_apply_intent_job_ids`) skips a stamped
--     click, so no surface asks about a listing that is gone.
--
-- No backfill: the rows already written stay as they are; this changes what the
-- next close does.
--
-- Reverse: restore `private.poof_closed_listing` from 20260914120000, then drop
-- `job_apply_intents.listing_closed_at`.

begin;

set local lock_timeout = '5s';

alter table public.job_apply_intents
    add column if not exists listing_closed_at timestamptz;

comment on column public.job_apply_intents.listing_closed_at is
    'When the listing this click was on closed. Set only by private.poof_closed_listing; a stamped click is never asked "did you submit?".';

create or replace function private.poof_closed_listing()
returns trigger
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
    recipient record;
    headline text;
    similar_url text;
begin
    headline := coalesce(nullif(btrim(NEW.job_title), ''), 'A role you saved')
        || coalesce(' at ' || nullif(btrim(NEW.company_name), ''), '')
        || ' closed';
    similar_url := case
        when nullif(btrim(NEW.role_domain), '') is null then '/market'
        else '/market?cluster=' || replace(replace(replace(
            btrim(NEW.role_domain), '%', '%25'), '&', '%26'), ' ', '%20')
    end;

    update public.job_apply_intents
       set listing_closed_at = now()
     where job_id = NEW.job_id
       and listing_closed_at is null;

    for recipient in
        select w.user_id, bool_or(w.tailored) as tailored
        from (
            select user_id, false as tailored
              from public.job_applications
             where job_id = NEW.job_id
               and coalesce(status, 'saved') = 'saved'
            union all
            select user_id, true
              from public.cv_versions
             where job_id = NEW.job_id
               and user_id is not null
            union all
            select user_id, false
              from public.job_apply_intents
             where job_id = NEW.job_id
        ) w
        where not exists (
            select 1 from public.job_applications a
             where a.user_id = w.user_id
               and a.job_id = NEW.job_id
               and coalesce(a.status, 'saved') <> 'saved'
        )
        group by w.user_id
    loop
        insert into public.user_notifications (
            user_id, kind, source_id, job_id, title, body,
            action_url, state, match_count, read_at, created_at
        ) values (
            recipient.user_id,
            'listing_vanished',
            NEW.job_id,
            NEW.job_id,
            headline,
            case when recipient.tailored
                then 'Your CV for it fits roles like it that are still open.'
                else 'Roles like it are still open.'
            end,
            similar_url,
            null,
            1,
            null,
            now()
        )
        on conflict (user_id, kind, source_id) do update
            set read_at = null,
                created_at = now(),
                title = excluded.title,
                body = excluded.body,
                action_url = excluded.action_url;
    end loop;

    return NEW;
end;
$$;

commit;
