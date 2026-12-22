-- The bell's two switches (Notifications v2, Shivam 2026-12-23).
--
-- Settings › Notifications in the GitHub-style preview carries three toggles:
-- New matches, "Did you submit?" reminders, Weekly digest email. The digest
-- already has its own switch (`digest_unsubscribed_at`, 20261013150000) and
-- sends nothing until #59 is approved, so it gets no toggle yet: a switch for
-- an email that never arrives is a dead control. These are the other two.
--
-- Both default on: what the bell showed before this migration is what it shows
-- after it, until the person changes it. Additive; reverse by dropping them.

begin;

set local lock_timeout = '5s';

alter table public.user_profiles
    add column if not exists notify_new_matches boolean not null default true,
    add column if not exists notify_submit_reminders boolean not null default true;

comment on column public.user_profiles.notify_new_matches is
    'Bell shows new-match rows (new_jobs, fresh_matches). Settings › Notifications.';
comment on column public.user_profiles.notify_submit_reminders is
    'Bell shows "Did you submit?" for unanswered Apply clicks. Settings › Notifications.';

commit;
