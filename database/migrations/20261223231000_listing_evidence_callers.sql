-- The three database callers of Listing Evidence. Spec #81.
--
--   ingest_job_observations              writes text, then says `listed`
--   capture_job_feedback_observation     says what the person reported
--   poof_closed_listing / return_user_reported_listing
--                                        tell people what happened, truthfully
--
-- The importer fix is here. Since 2026-12-12 the scraper sends four columns for
-- a posting whose description it could not read. This function tried to INSERT
-- them, Postgres checks NOT NULL before it finds the conflict, and the company's
-- import died: 16 of 251 companies on 2026-12-21.
--
-- The scraper calls `ingest_job_observations(p_rows)`; `p_listed_at` is optional,
-- so the older scraper keeps working.
--
-- Reverse: drop `ingest_job_observations(jsonb, timestamptz)`, then re-run the
-- function bodies in 20261103130000 (ingest), 20261223090000 (poof), 20260805c
-- (return) and 20260914120000 (capture).

begin;

set local lock_timeout = '5s';

-- ── The importer's write ────────────────────────────────────────────────────

drop function if exists public.ingest_job_observations(jsonb);

create function public.ingest_job_observations(
  p_rows jsonb,
  p_listed_at timestamptz default now()
)
returns jsonb
language plpgsql
set search_path = ''
as $$
declare
  v_total integer;
  v_keys text[];
  v_unknown text[];
  v_content text[];
  v_stamps text[];
  v_insert_cols text;
  v_update_set text;
  v_changed_upsert text := 'false';
  v_changed_stamp text := 'false';
  v_inserted integer := 0;
  v_updated integer := 0;
  v_stamped integer := 0;
  v_dark text[];
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' or jsonb_array_length(p_rows) = 0 then
    return jsonb_build_object('rows', 0, 'inserted', 0, 'updated', 0, 'stamped', 0, 'unchanged', 0);
  end if;
  v_total := jsonb_array_length(p_rows);

  -- `is_active` is accepted and ignored: a listing's live state is decided by
  -- record_listing_evidence below, never written as content.
  select array_agg(k order by k) into v_keys
    from jsonb_object_keys(p_rows -> 0) as k where k <> 'is_active';

  if not ('job_id' = any (v_keys)) then
    raise exception 'ingest_job_observations: every row needs job_id';
  end if;

  if exists (
    select 1
      from jsonb_array_elements(p_rows) as e
     where (select array_agg(k order by k) from jsonb_object_keys(e) as k where k <> 'is_active')
             is distinct from v_keys
  ) then
    raise exception 'ingest_job_observations: rows in one batch must share one key set';
  end if;

  select array_agg(k) into v_unknown
    from unnest(v_keys) as k
   where not exists (
     select 1
       from pg_catalog.pg_attribute as a
      where a.attrelid = 'public.jobs'::regclass
        and a.attname = k
        and a.attnum > 0
        and not a.attisdropped
   );
  if v_unknown is not null then
    raise exception 'ingest_job_observations: not jobs columns: %', array_to_string(v_unknown, ', ');
  end if;

  v_content := array(
    select k from unnest(v_keys) as k
     where k not in ('job_id', 'first_seen', 'last_seen', 'batch_date')
  );
  v_stamps := array(
    select k from unnest(v_keys) as k where k in ('last_seen', 'batch_date')
  );

  if cardinality(v_content) > 0 then
    v_changed_upsert := format(
      '(%s) is distinct from (%s)',
      (select string_agg(format('j.%I', k), ', ') from unnest(v_content) as k),
      (select string_agg(format('excluded.%I', k), ', ') from unnest(v_content) as k)
    );
    v_changed_stamp := format(
      '(%s) is distinct from (%s)',
      (select string_agg(format('j.%I', k), ', ') from unnest(v_content) as k),
      (select string_agg(format('s.%I', k), ', ') from unnest(v_content) as k)
    );
  end if;

  v_insert_cols := (select string_agg(format('%I', k), ', ') from unnest(v_keys) as k);
  v_update_set := (
    select string_agg(format('%1$I = excluded.%1$I', k), ', ')
      from unnest(v_keys) as k
     where k not in ('job_id', 'first_seen')
  );

  -- A batch with no content column is a sighting of a job that exists. An INSERT
  -- of it fails on the first NOT NULL column, before the conflict is found.
  if cardinality(v_content) > 0 then
    execute format(
      $sql$
      with written as (
        insert into public.jobs as j (%1$s)
        select %1$s from jsonb_populate_recordset(null::public.jobs, $1)
        on conflict (job_id) do update set %2$s
        where %3$s
        returning (j.xmax = 0) as inserted
      )
      select count(*) filter (where inserted), count(*) filter (where not inserted) from written
      $sql$,
      v_insert_cols, v_update_set, v_changed_upsert
    )
    into v_inserted, v_updated
    using p_rows;
  end if;

  if cardinality(v_stamps) > 0 then
    execute format(
      $sql$
      update public.jobs as j
         set %1$s
        from jsonb_populate_recordset(null::public.jobs, $1) as s
       where j.job_id = s.job_id
         and not (%2$s)
         and (%3$s) is distinct from (%4$s)
      $sql$,
      (select string_agg(format('%1$I = s.%1$I', k), ', ') from unnest(v_stamps) as k),
      v_changed_stamp,
      (select string_agg(format('j.%I', k), ', ') from unnest(v_stamps) as k),
      (select string_agg(format('s.%I', k), ', ') from unnest(v_stamps) as k)
    )
    using p_rows;
    get diagnostics v_stamped = row_count;
  end if;

  -- Seen on the company's list, so it is open: a new or closed job is live in this
  -- same transaction. A job already live is left to the run's own `listed`, which
  -- carries the run id.
  select array_agg(j.job_id) into v_dark
    from public.jobs as j
   where j.job_id in (select e ->> 'job_id' from jsonb_array_elements(p_rows) as e)
     and not public.listing_is_live(j);
  if v_dark is not null then
    perform public.record_listing_evidence('listed', v_dark, p_listed_at);
  end if;

  return jsonb_build_object(
    'rows', v_total,
    'inserted', v_inserted,
    'updated', v_updated,
    'stamped', v_stamped,
    'unchanged', v_total - v_inserted - v_updated - v_stamped
  );
end;
$$;

revoke all on function public.ingest_job_observations(jsonb, timestamptz) from public, anon, authenticated;
grant execute on function public.ingest_job_observations(jsonb, timestamptz) to service_role;

-- ── What people are told ────────────────────────────────────────────────────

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
        || coalesce(' at ' || nullif(btrim(NEW.company_name), ''), '');
    headline := case
        -- Nobody could confirm it for 60 days. That is not the same as closed.
        when NEW.confidence_reason = 'unconfirmed_60_days'
            then 'We can no longer confirm ' || headline
        else headline || ' closed'
    end;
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

CREATE OR REPLACE FUNCTION private.return_user_reported_listing()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, private
AS $$
DECLARE
    reporter RECORD;
BEGIN
    FOR reporter IN
        SELECT DISTINCT o.user_id
          FROM public.job_listing_observations o
         WHERE o.job_id = NEW.job_id
           AND o.observer = 'user'
           AND o.result = 'closed'
           AND o.user_id IS NOT NULL
    LOOP
        -- Hand the job back: undo only the dismissal this report created.
        DELETE FROM public.user_dismissed_job_cards
         WHERE user_id = reporter.user_id
           AND job_id = NEW.job_id;

        -- And say so. A job reappearing with no explanation is the same silence
        -- the report itself used to answer with.
        INSERT INTO public.user_notifications (
            user_id, kind, source_id, job_id, title, body,
            action_url, state, match_count, read_at, created_at
        ) VALUES (
            reporter.user_id,
            'listing_reopened',
            NEW.job_id,
            NEW.job_id,
            COALESCE(NEW.job_title, 'A role you reported') || ' is open again',
            'The company lists this job as open.',
            '/cv?jobId=' || NEW.job_id,
            NULL,
            1,
            NULL,
            NOW()
        )
        ON CONFLICT (user_id, kind, source_id) DO UPDATE
            SET read_at = NULL,
                created_at = NOW(),
                title = EXCLUDED.title,
                body = EXCLUDED.body,
                action_url = EXCLUDED.action_url;
    END LOOP;
    RETURN NEW;
END;
$$;

-- ── What a person tells us ──────────────────────────────────────────────────

create or replace function private.capture_job_feedback_observation()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_kind   text;
  v_result text;
begin
  if NEW.feedback_kind <> 'quality' then
    return NEW;
  end if;
  select k.kind, k.result into v_kind, v_result
    from (values
      ('apply_link_live',       'reported_open',     'apply_live'),
      ('apply_link_closed',     'reported_closed',   'closed'),
      ('posting_inactive',      'reported_closed',   'closed'),
      ('apply_redirected',      'reported_doubtful', 'redirected'),
      ('apply_wrong_role',      'reported_doubtful', 'wrong_role'),
      ('apply_technical_error', 'reported_doubtful', 'error')
    ) as k(code, kind, result)
   where k.code = NEW.reason_code;
  if v_kind is null then
    return NEW;
  end if;

  perform public.record_listing_evidence(
    v_kind,
    array[NEW.job_id],
    NEW.created_at,
    case when v_kind = 'reported_doubtful' then 'user_' || v_result end,
    jsonb_build_object(
      'user_id', NEW.user_id,
      'client_event_id', NEW.client_event_id,
      'result', v_result,
      'surface', NEW.surface,
      'feedback_event_id', NEW.id,
      'version', 'feedback-v2'
    )
  );
  return NEW;
end;
$$;

commit;

notify pgrst, 'reload schema';
