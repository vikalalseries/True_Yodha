-- Human Check: Master CV rewrite (`cv_rewrite`), external PDF/DOCX delivery,
-- and 3-month (1 quarter) continuous CV support until a job is landed.
--
-- LinkedIn Services CV writing leads need to request a full CV rewrite without
-- first picking & tailoring a single job on Myro. The reviewer can deliver
-- either by editing/saving a CV version inside Myro (`reviewed_cv_version_id`)
-- or by uploading a finished PDF/DOCX written outside Myro (`delivered_file_path`),
-- or both. Continuous CV support stays active for 90 days (`support_until`) or
-- until the buyer marks a job landed (`landed_at`), allowing follow-up revision
-- passes on the same ₹199 Apply Pack.
--
-- Additive & reversible: existing rows keep the new nullable columns null and
-- `revision_count = 0`. Reverse: drop the new columns and restore the two
-- widened CHECK constraints (`human_checks_kind_check`,
-- `human_checks_delivered_is_signed`).

begin;

alter table public.human_checks
    add column if not exists target_role text null,
    add column if not exists brief text null,
    add column if not exists delivered_file_path text null,
    add column if not exists delivered_file_name text null,
    add column if not exists support_until timestamptz null,
    add column if not exists landed_at timestamptz null,
    add column if not exists revision_count integer not null default 0;

alter table public.human_checks drop constraint if exists human_checks_kind_check;
alter table public.human_checks
    add constraint human_checks_kind_check
        check (kind in ('cv_job', 'cv_rewrite', 'linkedin', 'search'));

alter table public.human_checks drop constraint if exists human_checks_delivered_is_signed;
alter table public.human_checks
    add constraint human_checks_delivered_is_signed check (
        status <> 'delivered'
        or (
            delivered_at is not null
            and note is not null
            and reviewer_name is not null
            and (
                (kind = 'cv_job' and (reviewed_cv_version_id is not null or delivered_file_path is not null))
                or (kind = 'cv_rewrite' and (reviewed_cv_version_id is not null or delivered_file_path is not null))
                or (kind = 'linkedin' and blocks is not null)
                or kind = 'search'
            )
        )
    );

grant select (
    target_role,
    brief,
    delivered_file_name,
    support_until,
    landed_at,
    revision_count
) on public.human_checks to authenticated;

commit;

notify pgrst, 'reload schema';
