-- Listing Evidence, tested through its interface (spec #81 section 5).
--
-- One block that ends in ROLLBACK. CI runs it on a Postgres container over
-- `listing_evidence_schema.sql`; it also runs as it stands against the real
-- schema, because it only touches rows it inserts and keeps none of them.

begin;

do $test$
declare
  t0 constant timestamptz := now() - interval '3 days';
  r  jsonb;
  reporter uuid := (select id from auth.users order by created_at limit 1);
  saver    uuid := (select id from auth.users order by created_at offset 1 limit 1);

  -- Every case starts from a job it makes itself.
begin
  create temp table expected (name text, ok boolean) on commit drop;

  insert into public.jobs (job_id, job_title, job_description, company_name, apply_url, is_active,
                           listing_confidence, confidence_reason, last_verified_live_at, lifecycle_updated_at, last_seen)
  select 'zz-test-' || k, 'Engineer', 'Real text', 'ZZ Test Co', 'https://example.invalid/' || k, true,
         'active', 'complete_source_seen', t0, t0, 20260101
    from unnest(array['missing','older','tie','repeat','sight','user','user2','doubt','refused','thirty','sixty','ancient','clash','told']) as k;

  -- The rows `hold_known_descriptions` really builds. This is the crash of 2026-12-21.
  r := public.ingest_job_observations(jsonb_build_array(
    jsonb_build_object('job_id', 'zz-test-sight', 'last_seen', 20261223, 'batch_date', 20261223, 'is_active', true),
    jsonb_build_object('job_id', 'zz-test-nobody', 'last_seen', 20261223, 'batch_date', 20261223, 'is_active', true)));
  insert into expected select 'a sighting stamps the job that exists',
    (r ->> 'stamped')::int = 1 and exists (select 1 from public.jobs where job_id = 'zz-test-sight' and last_seen = 20261223 and job_description = 'Real text');
  insert into expected select 'a sighting of an unknown job inserts nothing',
    not exists (select 1 from public.jobs where job_id = 'zz-test-nobody');

  -- A posting whose description could not be read still brings its new link.
  perform public.ingest_job_observations(jsonb_build_array(
    jsonb_build_object('job_id', 'zz-test-sight', 'apply_url', 'https://new.invalid/1', 'last_seen', 20261224, 'batch_date', 20261224),
    jsonb_build_object('job_id', 'zz-test-nobody', 'apply_url', 'https://new.invalid/2', 'last_seen', 20261224, 'batch_date', 20261224)));
  insert into expected select 'a partial row updates the link and keeps the text',
    exists (select 1 from public.jobs where job_id = 'zz-test-sight' and apply_url = 'https://new.invalid/1'
              and job_description = 'Real text' and last_seen = 20261224);
  insert into expected select 'a partial row for an unknown job inserts nothing',
    not exists (select 1 from public.jobs where job_id = 'zz-test-nobody');

  -- A new job is live in the write that saved it.
  perform public.ingest_job_observations(jsonb_build_array(jsonb_build_object(
    'job_id', 'zz-test-new', 'job_title', 'Analyst', 'job_description', 'Text', 'company_name', 'ZZ Test Co',
    'industry', 'Technology', 'last_seen', 20261223, 'first_seen', 20261223, 'batch_date', 20261223, 'is_active', true)));
  insert into expected select 'a new job is live at once',
    exists (select 1 from public.jobs j where job_id = 'zz-test-new' and public.listing_is_live(j)
              and last_conclusive_verification_at is null and reactivated_at is null);

  -- Missing from a complete list.
  perform public.record_listing_evidence('missing', array['zz-test-missing'], now() - interval '1 minute');
  insert into expected select 'missing closes and starts the one-hour clock',
    exists (select 1 from public.jobs where job_id = 'zz-test-missing' and not is_active and listing_confidence = 'closed'
              and deletion_eligible_at between now() + interval '59 minutes' and now() + interval '61 minutes');
  r := public.record_listing_evidence('missing', array['zz-test-missing'], now());
  insert into expected select 'a second miss does not move the clock', (r ->> 'skipped')::int = 1;

  -- Seen again: it reopens, and says so in history.
  perform public.record_listing_evidence('listed', array['zz-test-missing'], now());
  insert into expected select 'a later list reopens it, with no clock left',
    exists (select 1 from public.jobs j where job_id = 'zz-test-missing' and public.listing_is_live(j)
              and deletion_eligible_at is null and retired_at is null and reactivated_at is not null);

  -- Newer evidence wins.
  r := public.record_listing_evidence('missing', array['zz-test-older'], t0 - interval '1 hour');
  insert into expected select 'older evidence is skipped',
    (r ->> 'skipped')::int = 1 and exists (select 1 from public.jobs j where job_id = 'zz-test-older' and public.listing_is_live(j));
  perform public.record_listing_evidence('checked_closed', array['zz-test-tie'], now());
  r := public.record_listing_evidence('listed', array['zz-test-tie'], now());
  insert into expected select 'on a tie the check beats the list',
    (r ->> 'skipped')::int = 1 and exists (select 1 from public.jobs where job_id = 'zz-test-tie' and listing_confidence = 'closed');

  perform public.record_listing_evidence('listed', array['zz-test-repeat'], now());
  r := public.record_listing_evidence('listed', array['zz-test-repeat'], now());
  insert into expected select 'a repeat sighting on one day writes nothing', (r ->> 'skipped')::int = 1;

  -- A check that found it open is what a card calls confirmed. A list is not.
  insert into expected select 'a list is never read as a check',
    exists (select 1 from public.jobs where job_id = 'zz-test-repeat' and last_conclusive_verification_at is null);
  perform public.record_listing_evidence('checked_open', array['zz-test-repeat'], now());
  insert into expected select 'an open check stamps the three clocks in one instant',
    exists (select 1 from public.jobs where job_id = 'zz-test-repeat'
              and last_conclusive_verification_at = last_verified_live_at and reactivated_at = last_verified_live_at);

  -- The user is correct.
  perform public.record_listing_evidence('reported_closed', array['zz-test-user'], now() - interval '2 hours');
  perform public.record_listing_evidence('checked_open', array['zz-test-user'], now() - interval '1 hour');
  insert into expected select 'no check reopens what a user reported closed',
    exists (select 1 from public.jobs where job_id = 'zz-test-user' and listing_confidence = 'closed' and confidence_reason = 'user_closed');
  r := public.record_listing_evidence('listed', array['zz-test-user'], now() - interval '3 hours');
  insert into expected select 'a list read before the report does not reopen it', (r ->> 'skipped')::int = 1;
  perform public.record_listing_evidence('listed', array['zz-test-user'], now());
  insert into expected select 'a list read after the report does',
    exists (select 1 from public.jobs j where job_id = 'zz-test-user' and public.listing_is_live(j));
  perform public.record_listing_evidence('checked_closed', array['zz-test-user2'], now() - interval '1 hour');
  perform public.record_listing_evidence('reported_open', array['zz-test-user2'], now());
  insert into expected select 'a user who says it is open is believed',
    exists (select 1 from public.jobs j where job_id = 'zz-test-user2' and public.listing_is_live(j));

  -- The same, from the report itself, and what each person is told.
  insert into public.job_applications (user_id, job_id, status) values (saver, 'zz-test-told', 'saved'), (saver, 'zz-test-sixty', 'saved');
  insert into public.job_feedback_events (client_event_id, job_id, user_id, feedback_kind, reason_code, surface)
  values (gen_random_uuid(), 'zz-test-told', reporter, 'quality', 'apply_link_closed', 'job_detail');
  insert into expected select 'one report closes it for everyone and is kept with its author',
    exists (select 1 from public.jobs where job_id = 'zz-test-told' and listing_confidence = 'closed' and confidence_reason = 'user_closed')
    and exists (select 1 from public.job_listing_observations where job_id = 'zz-test-told' and user_id = reporter and result = 'closed');
  insert into expected select 'the person who saved it is told it closed',
    exists (select 1 from public.user_notifications where job_id = 'zz-test-told' and user_id = saver and title = 'Engineer at ZZ Test Co closed');
  -- `now()` stands still inside a transaction, so the report is moved back a minute.
  perform set_config('myro.listing_evidence', 'on', true);
  update public.jobs set lifecycle_updated_at = now() - interval '1 minute' where job_id = 'zz-test-told';
  perform set_config('myro.listing_evidence', '', true);
  perform public.record_listing_evidence('listed', array['zz-test-told'], now());
  insert into expected select 'the reporter is told when the company still lists it',
    exists (select 1 from public.user_notifications where job_id = 'zz-test-told' and user_id = reporter
              and kind = 'listing_reopened' and body = 'The company lists this job as open.');

  -- Doubt hides. It never half-opens a closed job.
  perform public.record_listing_evidence('check_doubtful', array['zz-test-doubt'], now() - interval '1 hour');
  insert into expected select 'doubt hides',
    exists (select 1 from public.jobs where job_id = 'zz-test-doubt' and is_active and listing_confidence = 'uncertain');
  perform public.record_listing_evidence('checked_closed', array['zz-test-doubt'], now() - interval '30 minutes');
  r := public.record_listing_evidence('check_doubtful', array['zz-test-doubt'], now());
  insert into expected select 'doubt leaves a closed job closed', (r ->> 'skipped')::int = 1;

  -- One refused read is noise. Two are not.
  perform public.record_listing_evidence('check_unanswered', array['zz-test-refused'], now() - interval '1 hour');
  insert into expected select 'one refused check changes nothing shown',
    exists (select 1 from public.jobs j where job_id = 'zz-test-refused' and public.listing_is_live(j));
  perform public.record_listing_evidence('check_unanswered', array['zz-test-refused'], now());
  insert into expected select 'two in a row hide it',
    exists (select 1 from public.jobs where job_id = 'zz-test-refused' and listing_confidence = 'uncertain');

  -- A closed row the old importer half-reopened (is_active, still closed).
  perform public.record_listing_evidence('missing', array['zz-test-clash'], now() - interval '1 hour');
  perform set_config('myro.listing_evidence', 'on', true);
  update public.jobs set is_active = true where job_id = 'zz-test-clash';
  perform set_config('myro.listing_evidence', '', true);
  perform public.record_listing_evidence('listed', array['zz-test-clash'], now());
  insert into expected select 'a half-open row is put right by the next sighting',
    exists (select 1 from public.jobs j where job_id = 'zz-test-clash' and public.listing_is_live(j) and retired_at is null);

  -- 30 and 60 days.
  perform set_config('myro.listing_evidence', 'on', true);
  update public.jobs set last_verified_live_at = now() - interval '31 days', lifecycle_updated_at = now() - interval '31 days' where job_id = 'zz-test-thirty';
  update public.jobs set last_verified_live_at = now() - interval '61 days', lifecycle_updated_at = now() - interval '31 days', listing_confidence = 'uncertain' where job_id = 'zz-test-sixty';
  update public.jobs set last_verified_live_at = now() - interval '90 days', lifecycle_updated_at = now() - interval '90 days' where job_id = 'zz-test-ancient';
  perform set_config('myro.listing_evidence', '', true);
  perform public.record_listing_evidence('unconfirmed', array['zz-test-thirty', 'zz-test-sixty', 'zz-test-repeat', 'zz-test-ancient']);
  insert into expected select '30 days unconfirmed hides, not closes',
    exists (select 1 from public.jobs where job_id = 'zz-test-thirty' and is_active and listing_confidence = 'uncertain' and confidence_reason = 'unconfirmed_30_days' and retired_at is null);
  insert into expected select '60 days unconfirmed removes',
    exists (select 1 from public.jobs where job_id = 'zz-test-sixty' and not is_active and confidence_reason = 'unconfirmed_60_days');
  insert into expected select 'after 60 days nobody is told it closed',
    exists (select 1 from public.user_notifications where job_id = 'zz-test-sixty' and user_id = saver
              and title = 'We can no longer confirm Engineer at ZZ Test Co');
  insert into expected select 'a job is hidden before it is ever removed',
    exists (select 1 from public.jobs where job_id = 'zz-test-ancient' and is_active and listing_confidence = 'uncertain');
  insert into expected select 'a confirmed job does not age',
    exists (select 1 from public.jobs j where job_id = 'zz-test-repeat' and public.listing_is_live(j));

  -- History keeps changes, not sightings.
  insert into expected select 'history has the closing and the reopening, not the repeats',
    (select count(*) from public.job_listing_observations where job_id = 'zz-test-missing') = 2
    and not exists (select 1 from public.job_listing_observations where job_id = 'zz-test-new');

  -- The nightly step names a company nobody confirms, and /health reads what it kept.
  insert into public.jobs (job_id, job_title, job_description, company_name, apply_url, is_active,
                           listing_confidence, confidence_reason, last_verified_live_at, lifecycle_updated_at)
  select 'zz-quiet-' || n, 'Engineer', 'Real text', 'ZZ Quiet Co', 'https://example.invalid/' || n, true, 'active', 'complete_source_seen',
         now() - interval '20 days', now() - interval '20 days'
    from generate_series(1, 50) as n;
  perform public.hide_unconfirmed_listings(1.0);
  insert into expected select 'a company with 50 jobs nobody confirmed is named',
    exists (select 1 from public.companies_unconfirmed() where company_name = 'ZZ Quiet Co' and unconfirmed = 50);
  insert into expected select 'a job unconfirmed for 20 days is still shown',
    exists (select 1 from public.jobs j where job_id = 'zz-quiet-1' and public.listing_is_live(j));

  -- NXP refused every request and still took 118 of the first round's 120 places.
  create temp table claimed on commit drop as select c.job_id from public.claim_listings_to_check(20) as c;
  insert into expected select 'one company never fills a check round',
    (select count(*) from claimed) > 0
    and (select max(n) from (select count(*) as n from claimed join public.jobs using (job_id) group by company_name) as per) <= 8;

  -- Nothing else may decide. (Skipped where the lock is not applied yet.)
  if exists (select 1 from pg_trigger where tgname = 'only_evidence_decides') then
    begin
      update public.jobs set is_active = false, listing_confidence = 'closed' where job_id = 'zz-test-new';
      insert into expected values ('a direct write to the live state is refused', false);
    exception when raise_exception then
      insert into expected values ('a direct write to the live state is refused', true);
    end;
    update public.jobs set job_title = 'Senior Analyst' where job_id = 'zz-test-new';
    insert into expected select 'text can still be written',
      exists (select 1 from public.jobs where job_id = 'zz-test-new' and job_title = 'Senior Analyst');
  end if;

  begin
    perform public.record_listing_evidence('guessed', array['zz-test-new']);
    insert into expected values ('an unknown kind is refused', false);
  exception when raise_exception then
    insert into expected values ('an unknown kind is refused', true);
  end;

  if exists (select 1 from expected where ok is not true) then
    raise exception 'FAILED: %', (select string_agg(name, ' | ') from expected where ok is not true);
  end if;
  raise notice 'listing evidence: % cases passed', (select count(*) from expected);
end;
$test$;

rollback;
