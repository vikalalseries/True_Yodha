-- A job whose text changes gets its skills read again.
--
-- When a job's text changed, the trigger below deleted its skills, which also
-- cleared its role family and chips, and queued the new text for the tagging
-- model. Skills are Stage A's since 2026-08-07, and Stage A's queue is filled only
-- on INSERT, so nothing read them again. On 2026-12-24 a run gave 9,045 Accenture
-- jobs their real descriptions and took their skills away. 13,224 live jobs were in
-- that state, 4,179 of them at other companies since October.
--
-- 1. The trigger puts the job back in the queue in the same write.
-- 2. The jobs already stranded go back once: those Stage A last read before their
--    present text arrived. It finishes reads this bug dropped. The next drain (every
--    publish and every worker boot start one) takes them.
--
-- Reverse: re-create the function without the INSERT below. The re-read skills stay.

begin;

set local lock_timeout = '5s';

create or replace function private.queue_job_enrichment_change()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_should_queue boolean := false;
begin
  if tg_op = 'INSERT' then
    v_should_queue := new.enrichment_status = 'pending';
  else
    -- OLD.enrichment_status NULL is the historical cutover sentinel.
    if old.enrichment_status is not null
       and old.source_content_hash is not null
       and new.source_content_hash is distinct from old.source_content_hash then
      delete from public.job_skills where job_id = new.job_id;
      insert into public.skill_floor_queue as q (job_id) values (new.job_id)
        on conflict (job_id) do update
          set enqueued_at = now(), claimed_at = null, claimed_by = null, attempted_at = null, floored = false;
      v_should_queue := new.enrichment_status = 'pending';
    end if;
  end if;

  if v_should_queue then
    perform pgmq.send(
      'job_enrichment',
      jsonb_build_object(
        'job_id', new.job_id,
        'source_content_hash', new.source_content_hash,
        'enrichment_version', new.enrichment_version,
        'queued_at', new.enrichment_queued_at
      ),
      0
    );
  end if;

  return new;
end
$$;

update public.skill_floor_queue as q
   set enqueued_at = now(), claimed_at = null, claimed_by = null, attempted_at = null
  from public.jobs as j
 where j.job_id = q.job_id
   and j.is_active
   and q.floored is false
   and q.attempted_at < j.enrichment_queued_at;

commit;
