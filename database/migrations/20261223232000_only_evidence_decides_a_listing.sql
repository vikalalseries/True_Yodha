-- Only `record_listing_evidence` may change whether a listing is live. Spec #81.
--
-- Four writers had drifted apart and two more wrote half a state: on 2026-12-23
-- 15 rows were both active and closed. A rule in a document did not stop that,
-- so this one is in the database. It also stops an older copy of the scraper,
-- whose 30-day close would shut thousands of open jobs.
--
-- Applies to jobs that live on a company's career page. A Myro Supported role
-- (`listing_venue = 'myro'`) is opened and closed by the person who posted it.
-- INSERT is not covered: a new row starts `uncertain` and says nothing yet.
--
-- Apply after the backend that calls `record_listing_evidence` is deployed.
--
-- Reverse: drop trigger only_evidence_decides on public.jobs;
--          drop function private.only_evidence_decides();

begin;

set local lock_timeout = '5s';

create or replace function private.only_evidence_decides()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if coalesce(current_setting('myro.listing_evidence', true), '') <> 'on' then
    raise exception 'jobs.%: whether a listing is live is decided by record_listing_evidence', OLD.job_id
      using hint = 'Call public.record_listing_evidence(kind, job_ids, observed_at). See specs/ARCHITECTURE_LISTING_EVIDENCE.md.';
  end if;
  return NEW;
end;
$$;

drop trigger if exists only_evidence_decides on public.jobs;
create trigger only_evidence_decides
  before update of is_active, listing_confidence, confidence_reason, last_verified_live_at,
                   last_conclusive_verification_at, reactivated_at, retired_at,
                   quarantined_at, quarantine_until, deletion_eligible_at, lifecycle_updated_at
  on public.jobs
  for each row
  when (OLD.listing_venue = 'career_page' and (
    OLD.is_active, OLD.listing_confidence, OLD.confidence_reason, OLD.last_verified_live_at,
    OLD.last_conclusive_verification_at, OLD.reactivated_at, OLD.retired_at,
    OLD.quarantined_at, OLD.quarantine_until, OLD.deletion_eligible_at, OLD.lifecycle_updated_at
  ) is distinct from (
    NEW.is_active, NEW.listing_confidence, NEW.confidence_reason, NEW.last_verified_live_at,
    NEW.last_conclusive_verification_at, NEW.reactivated_at, NEW.retired_at,
    NEW.quarantined_at, NEW.quarantine_until, NEW.deletion_eligible_at, NEW.lifecycle_updated_at
  ))
  execute function private.only_evidence_decides();

commit;
