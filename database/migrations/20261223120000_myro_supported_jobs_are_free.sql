-- DECISIONS ENG9 (Shivam, 2026-12-23): Myro Supported is free for the person.
--
-- Applying to an opening posted on Myro sends the CV written for that role, and
-- writing it is an AI press, so a free apply sat behind the 100-coin job pass.
-- Myro now pays for the first pass on an opening it hosts: 30 presses at 0
-- coins. The 31st opens the next pass at the normal price, which is what keeps
-- one cleared post from being a door to unlimited free AI. Judging a hosted
-- opening is not metered either (it runs by itself when they apply).
--
-- Only a CLEARED post counts. A post nobody at Myro has read is not Myro
-- Supported, and anyone can write one.
--
-- Rollback: re-run the bodies of job_press_cost and settle_job_press from
--           20261210100000 and meter_judged_jobs from 20261212120000, then
--           DROP FUNCTION public.job_first_pass_free(uuid, text);
--           DROP FUNCTION public.job_is_myro_supported(text);

CREATE OR REPLACE FUNCTION public.job_is_myro_supported(p_job_id text)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
    SELECT EXISTS (
        SELECT 1
        FROM   public.jobs
        WHERE  job_id = p_job_id
          AND  listing_venue = 'myro'
          AND  hosted_review = 'cleared'
    );
$function$;


-- Whose first pass opens at 0 coins: a job Myro hosts, or one paid for before
-- passes existed. The one rule both functions below ask.
CREATE OR REPLACE FUNCTION public.job_first_pass_free(p_user_id uuid, p_job_id text)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
    SELECT public.job_is_myro_supported(p_job_id)
        OR public.job_paid_before_passes(p_user_id, p_job_id);
$function$;

-- What one press of `p_weight` on this job would cost now: 0 when the open pass
-- has room or the first pass is free, else the pass price. Reads only.
CREATE OR REPLACE FUNCTION public.job_press_cost(
    p_user_id uuid, p_job_id text, p_weight integer, p_price integer, p_limit integer
)
RETURNS integer
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
DECLARE
    v_pass public.job_passes%ROWTYPE;
BEGIN
    SELECT * INTO v_pass
    FROM   public.job_passes
    WHERE  user_id = p_user_id AND job_id = p_job_id
    ORDER  BY generation DESC
    LIMIT  1;

    IF FOUND AND v_pass.presses + p_weight <= p_limit THEN
        RETURN 0;
    END IF;
    IF NOT FOUND AND public.job_first_pass_free(p_user_id, p_job_id) THEN
        RETURN 0;
    END IF;
    RETURN p_price;
END;
$function$;


-- Settle one delivered press on a job. Returns
--   {pass_id, opened, charged, balance}   balance null when no coins moved
--   {refused: true, balance}              when opening a pass needs coins the person lacks
CREATE OR REPLACE FUNCTION public.settle_job_press(
    p_user_id uuid, p_job_id text, p_weight integer, p_price integer, p_limit integer
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
DECLARE
    v_balance integer;
    v_pass    public.job_passes%ROWTYPE;
    v_found   boolean;
    v_id      bigint;
BEGIN
    -- One person's presses settle one at a time.
    SELECT coin_balance INTO v_balance
    FROM   public.user_profiles
    WHERE  id = p_user_id
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'settle_job_press: no profile %', p_user_id;
    END IF;

    SELECT * INTO v_pass
    FROM   public.job_passes
    WHERE  user_id = p_user_id AND job_id = p_job_id
    ORDER  BY generation DESC
    LIMIT  1;
    v_found := FOUND;

    IF v_found AND v_pass.presses + p_weight <= p_limit THEN
        UPDATE public.job_passes SET presses = presses + p_weight WHERE id = v_pass.id;
        RETURN jsonb_build_object('pass_id', v_pass.id, 'opened', false, 'charged', 0, 'balance', NULL);
    END IF;

    IF NOT v_found AND public.job_first_pass_free(p_user_id, p_job_id) THEN
        INSERT INTO public.job_passes (user_id, job_id, generation, presses, coins)
        VALUES (p_user_id, p_job_id, 1, p_weight, 0)
        RETURNING id INTO v_id;
        RETURN jsonb_build_object('pass_id', v_id, 'opened', true, 'charged', 0, 'balance', NULL);
    END IF;

    IF v_balance < p_price THEN
        RETURN jsonb_build_object('refused', true, 'balance', v_balance);
    END IF;

    UPDATE public.user_profiles
    SET    coin_balance = coin_balance - p_price
    WHERE  id = p_user_id
    RETURNING coin_balance INTO v_balance;

    INSERT INTO public.job_passes (user_id, job_id, generation, presses, coins)
    VALUES (p_user_id, p_job_id, COALESCE(v_pass.generation, 0) + 1, p_weight, p_price)
    RETURNING id INTO v_id;

    INSERT INTO public.coin_ledger (user_id, delta, balance_after, action, ref_table, ref_id)
    VALUES (p_user_id, -p_price, v_balance, 'job_pass', 'job_passes', v_id::text);

    RETURN jsonb_build_object('pass_id', v_id, 'opened', true, 'charged', p_price, 'balance', v_balance);
END;
$function$;


-- Debit `p_price` (1) per fresh (user_id, job_id, eval_context_hash) verdict,
-- floored at 0 (never negative), rolling up into one `coin_ledger` row per
-- person per IST day (`action = 'judged_jobs'`, `ref_table = 'judged_day'`,
-- `ref_id = 'YYYY-MM-DD'`).
CREATE OR REPLACE FUNCTION public.meter_judged_jobs(
    p_user_id  uuid,
    p_job_ids  text[],
    p_eval_ctx text    DEFAULT '',
    p_price    integer DEFAULT 1,
    p_day      text    DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
DECLARE
    v_balance   integer;
    v_ctx       text    := COALESCE(p_eval_ctx, '');
    v_price     integer := GREATEST(COALESCE(p_price, 1), 1);
    v_day       text    := COALESCE(NULLIF(p_day, ''), to_char(now() AT TIME ZONE 'Asia/Kolkata', 'YYYY-MM-DD'));
    v_fresh     integer := 0;
    v_debit     integer := 0;
    v_ledger_id bigint;
BEGIN
    SELECT coin_balance INTO v_balance
    FROM   public.user_profiles
    WHERE  id = p_user_id
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'meter_judged_jobs: no profile %', p_user_id;
    END IF;

    IF p_job_ids IS NULL OR array_length(p_job_ids, 1) IS NULL THEN
        RETURN jsonb_build_object('charged_jobs', 0, 'debited', 0, 'balance', v_balance);
    END IF;

    INSERT INTO public.judged_job_charges (user_id, job_id, eval_context_hash)
    SELECT DISTINCT p_user_id, trim(jid), v_ctx
    FROM   unnest(p_job_ids) AS jid
    WHERE  jid IS NOT NULL AND trim(jid) <> ''
      AND  NOT public.job_is_myro_supported(trim(jid))
    ON CONFLICT DO NOTHING;

    GET DIAGNOSTICS v_fresh = ROW_COUNT;

    IF v_fresh = 0 THEN
        RETURN jsonb_build_object('charged_jobs', 0, 'debited', 0, 'balance', v_balance);
    END IF;

    -- Floor 0 (#68 Q6): never push a balance negative.
    v_debit := LEAST(GREATEST(v_balance, 0), v_fresh * v_price);

    IF v_debit = 0 THEN
        RETURN jsonb_build_object('charged_jobs', 0, 'debited', 0, 'balance', v_balance);
    END IF;

    UPDATE public.user_profiles
    SET    coin_balance = coin_balance - v_debit
    WHERE  id = p_user_id
    RETURNING coin_balance INTO v_balance;

    SELECT id INTO v_ledger_id
    FROM   public.coin_ledger
    WHERE  user_id   = p_user_id
      AND  action    = 'judged_jobs'
      AND  ref_table = 'judged_day'
      AND  ref_id    = v_day
    ORDER  BY id DESC
    LIMIT  1;

    IF v_ledger_id IS NOT NULL THEN
        UPDATE public.coin_ledger
        SET    delta         = delta - v_debit,
               balance_after = v_balance,
               created_at    = now()
        WHERE  id = v_ledger_id;
    ELSE
        INSERT INTO public.coin_ledger (user_id, delta, balance_after, action, ref_table, ref_id)
        VALUES (p_user_id, -v_debit, v_balance, 'judged_jobs', 'judged_day', v_day);
    END IF;

    RETURN jsonb_build_object('charged_jobs', v_fresh, 'debited', v_debit, 'balance', v_balance);
END;
$function$;


REVOKE EXECUTE ON FUNCTION public.job_is_myro_supported(text) FROM PUBLIC, anon, authenticated;
REVOKE EXECUTE ON FUNCTION public.job_first_pass_free(uuid, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.job_is_myro_supported(text) TO service_role;
GRANT EXECUTE ON FUNCTION public.job_first_pass_free(uuid, text) TO service_role;

NOTIFY pgrst, 'reload schema';
