-- A signed-in user cannot write their own coins or privileges (2026-12-24).
--
-- Found while moving private reads onto the user's token (DECISIONS OQ2): the
-- "own profile" policy on user_profiles is FOR ALL, and `authenticated` holds
-- table-wide INSERT/UPDATE/DELETE. The anon key ships in the web bundle, so any
-- signed-in person could PATCH /rest/v1/user_profiles?id=eq.<self> with
-- {"coin_balance": 99999}, or DELETE their row and insert it again for a second
-- welcome grant. No sign it was used: the ten balances above their ledger sum
-- are all pre-June history.
--
-- Profile edits still go through the token (PATCH /users/me), so the table
-- stays writable. What changes:
--   * A write made as `authenticated` or `anon` keeps the stored value of every
--     money, privilege and identity column; an insert made that way starts them
--     at their defaults, and the welcome trigger then grants as it always has.
--     Every legitimate writer of these columns uses the service role
--     (xp_service, settlement, user_provisioning, auth's LinkedIn revoke,
--     golden_digest) or a SECURITY DEFINER function, which this does not touch.
--   * Users cannot delete their profile row; nothing in the app does.
--
-- Reversible: DROP TRIGGER user_profiles_guard ON public.user_profiles;
--             DROP FUNCTION private.user_profiles_guard();
--             GRANT DELETE ON public.user_profiles TO authenticated, anon;

CREATE OR REPLACE FUNCTION private.user_profiles_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path TO ''
AS $$
BEGIN
    IF current_user NOT IN ('authenticated', 'anon') THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'INSERT' THEN
        NEW.coin_balance := 0;
        NEW.welcome_coins_granted := FALSE;
        NEW.linkedin_coins_granted := FALSE;
        NEW.linkedin_verified := FALSE;
        NEW.myrology_unlocked := FALSE;
        NEW.is_test_account := FALSE;
        NEW.referred_by_user_id := NULL;
        NEW.golden_list_since := NULL;
        RETURN NEW;
    END IF;
    NEW.id := OLD.id;
    NEW.email := OLD.email;
    NEW.created_at := OLD.created_at;
    NEW.coin_balance := OLD.coin_balance;
    NEW.welcome_coins_granted := OLD.welcome_coins_granted;
    NEW.linkedin_coins_granted := OLD.linkedin_coins_granted;
    NEW.linkedin_verified := OLD.linkedin_verified;
    NEW.myrology_unlocked := OLD.myrology_unlocked;
    NEW.is_test_account := OLD.is_test_account;
    NEW.referred_by_user_id := OLD.referred_by_user_id;
    NEW.golden_list_since := OLD.golden_list_since;
    RETURN NEW;
END;
$$;

-- BEFORE triggers fire in name order: "guard" runs before "welcome_xp", so a
-- token insert is zeroed first and then granted the welcome coins once.
DROP TRIGGER IF EXISTS user_profiles_guard ON public.user_profiles;
CREATE TRIGGER user_profiles_guard
    BEFORE INSERT OR UPDATE ON public.user_profiles
    FOR EACH ROW EXECUTE FUNCTION private.user_profiles_guard();

REVOKE DELETE ON public.user_profiles FROM authenticated, anon;
