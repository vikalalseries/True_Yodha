-- Keep listings honest between scrapes. Spec #81, slice S4 and the check round.
--
--   listing-check-round      hourly at :50  asks companies about up to 120 jobs
--                                           no list has confirmed for 10 days
--   listing-hide-unconfirmed 21:45 UTC      hides at 30 days, removes at 60
--                            (03:15 IST)
--
-- The 30-day step runs in the database and needs nothing else to be up. Both
-- leave a row in `listing_upkeep`, which /health and the Notice closer read.
--
-- Apply after the backend with POST /internal/listings/check is deployed.
--
-- Reverse: select cron.unschedule('listing-check-round');
--          select cron.unschedule('listing-hide-unconfirmed');

do $$
begin
  perform cron.unschedule(jobid) from cron.job
   where jobname in ('listing-check-round', 'listing-hide-unconfirmed');
end $$;

select cron.schedule(
  'listing-check-round',
  '50 * * * *',
  $cmd$
    select net.http_post(
      url := (select decrypted_secret from vault.decrypted_secrets
              where name = 'myro_api_base_url') || '/internal/listings/check',
      headers := jsonb_build_object(
        'Content-Type', 'application/json',
        'X-Myro-Refresh-Secret',
        (select decrypted_secret from vault.decrypted_secrets
         where name = 'myro_analytics_refresh_secret')
      ),
      body := '{}'::jsonb,
      timeout_milliseconds := 30000
    );
  $cmd$
);

select cron.schedule(
  'listing-hide-unconfirmed',
  '45 21 * * *',
  $cmd$ select public.hide_unconfirmed_listings(); $cmd$
);
