-- What a person did on the upload screen before leaving it.
--
-- 2026-12-23: 23 of the 53 partner (Finlatics SSO) arrivals in 30 days saw the
-- upload screen and left. Each one's whole trail was `upload_shown`: no file
-- ever picked, no CV described, never back. Converters uploaded a median 34s
-- after arriving, so the leavers most likely had no CV to hand; but nothing
-- recorded whether they opened the file chooser and cancelled, opened "No CV?
-- Describe your experience", or went to "Browse jobs instead".
--
-- upload_picker   — the file chooser opened (a pick that follows is `cv_upload_phase_events`)
-- upload_describe — "No CV? Describe your experience" opened
-- upload_browse   — "Browse jobs instead" followed
--
-- Additive (widens a CHECK). Reverse: re-add the 20261128100000 list after
-- deleting rows with these steps.

begin;

alter table public.core_loop_events drop constraint if exists core_loop_events_step_check;
alter table public.core_loop_events add constraint core_loop_events_step_check check (step in (
    'card_tailor', 'panel_opened', 'panel_tailor',
    'editor_opened', 'mentor_opened', 'downloaded',
    'apply_asked', 'applied',
    'door_shown', 'door_paste', 'door_extension', 'door_fit', 'job_imported',
    'weave_ran', 'review_done',
    'upload_shown', 'upload_picker', 'upload_describe', 'upload_browse',
    'room_opened'
));

notify pgrst, 'reload schema';

commit;
