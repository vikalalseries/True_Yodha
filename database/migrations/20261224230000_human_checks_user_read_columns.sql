-- Human Check user-visible read columns (R1 / DECISIONS OQ2).
--
-- GET /human-checks and GET /human-checks/{id}/file switched to the caller's
-- token client (`get_user_db`), while `SupabaseHumanCheckStore.for_user` and
-- `by_id` still ran `.select("*")`. Because `human_checks` grants column-level
-- SELECT to `authenticated` (withholding `contact_whatsapp` and `draft`),
-- PostgREST raised 42501 on every authed read (`unhandled_500:APIError:app/services/human_check.py:for_user`).
--
-- Expose boolean `has_contact` and `has_delivered_file` generated columns plus
-- `call_closed_at` and `delivered_file_path` (own rows only via RLS
-- `human_checks_select_own`). `contact_whatsapp` and `draft` stay revoked from
-- `authenticated` and `anon`.
--
-- Additive & reversible:
--   REVOKE SELECT (call_closed_at, has_contact, has_delivered_file, delivered_file_path)
--       ON public.human_checks FROM authenticated;
--   ALTER TABLE public.human_checks
--       DROP COLUMN IF EXISTS has_contact,
--       DROP COLUMN IF EXISTS has_delivered_file;

begin;

alter table public.human_checks
    add column if not exists has_contact boolean generated always as (
        contact_whatsapp is not null and btrim(contact_whatsapp) <> ''
    ) stored,
    add column if not exists has_delivered_file boolean generated always as (
        delivered_file_path is not null and btrim(delivered_file_path) <> ''
    ) stored;

grant select (
    call_closed_at,
    has_contact,
    has_delivered_file,
    delivered_file_path
) on public.human_checks to authenticated;

commit;

notify pgrst, 'reload schema';
