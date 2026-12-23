-- A partial row updates the job it names. Spec #81.
--
-- A posting whose description could not be read is sent without it, so the real
-- text is kept. That also withheld its link. NXP moved its whole site on
-- 2026-11-08, and after the first good run on 2026-12-24, 24 of its 182 live
-- jobs still opened the old address, which answers with an error.
--
-- The link comes from the list, not the description, so the scraper now sends it
-- for those postings too. Here: a row without a title updates an existing job and
-- is skipped for an unknown one. It is never an INSERT, which is the crash of
-- 2026-12-21.
--
-- Reverse: re-run `ingest_job_observations` from 20261223231000.

begin;

set local lock_timeout = '5s';

create or replace function public.ingest_job_observations(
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

  -- Only a whole row can be a new job. A partial one is news about a job that
  -- exists: an INSERT of it fails on the first NOT NULL column, before the
  -- conflict is found.
  if 'job_title' = any (v_content) then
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
  elsif cardinality(v_content) > 0 then
    execute format(
      $sql$
      update public.jobs as j
         set %1$s
        from jsonb_populate_recordset(null::public.jobs, $1) as s
       where j.job_id = s.job_id
         and %2$s
      $sql$,
      (select string_agg(format('%1$I = s.%1$I', k), ', ')
         from unnest(v_keys) as k where k not in ('job_id', 'first_seen')),
      v_changed_stamp
    )
    using p_rows;
    get diagnostics v_updated = row_count;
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

commit;

notify pgrst, 'reload schema';
