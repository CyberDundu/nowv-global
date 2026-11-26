BEGIN;

CREATE OR REPLACE FUNCTION public.nowv_consume_email_verification(
    p_token_hash TEXT
)
RETURNS TABLE (
    verified BOOLEAN,
    user_id TEXT
)
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $function$
DECLARE
    v_user_id TEXT;
    v_email TEXT;
    v_verified_at TIMESTAMPTZ;
    v_expires_at TIMESTAMPTZ;
    v_consumed_at TIMESTAMPTZ;
    v_now TIMESTAMPTZ;
BEGIN
    IF p_token_hash IS NULL
       OR p_token_hash !~ '^[a-f0-9]{64}$'
    THEN
        RAISE EXCEPTION 'Invalid email verification token.';
    END IF;

    SELECT t.user_id
    INTO v_user_id
    FROM public.nowv_email_verification_tokens AS t
    WHERE t.token_hash = p_token_hash;

    IF NOT FOUND THEN
        RETURN QUERY SELECT FALSE, NULL::TEXT;
        RETURN;
    END IF;

    SELECT u.email, u.email_verified_at
    INTO v_email, v_verified_at
    FROM public.nowv_users AS u
    WHERE u.nowv_id = v_user_id
    FOR UPDATE;

    IF NOT FOUND OR v_email IS NULL OR v_verified_at IS NOT NULL THEN
        RETURN QUERY SELECT FALSE, NULL::TEXT;
        RETURN;
    END IF;

    SELECT t.expires_at, t.consumed_at
    INTO v_expires_at, v_consumed_at
    FROM public.nowv_email_verification_tokens AS t
    WHERE t.token_hash = p_token_hash
      AND t.user_id = v_user_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT FALSE, NULL::TEXT;
        RETURN;
    END IF;

    v_now := clock_timestamp();

    IF v_consumed_at IS NOT NULL OR v_expires_at <= v_now THEN
        RETURN QUERY SELECT FALSE, NULL::TEXT;
        RETURN;
    END IF;

    UPDATE public.nowv_users
    SET email_verified_at = v_now
    WHERE nowv_id = v_user_id
      AND email_verified_at IS NULL;

    UPDATE public.nowv_email_verification_tokens AS t
    SET consumed_at = v_now
    WHERE t.token_hash = p_token_hash;

    DELETE FROM public.nowv_email_verification_tokens AS t
    WHERE t.user_id = v_user_id
      AND t.token_hash <> p_token_hash;

    RETURN QUERY SELECT TRUE, v_user_id;
END;
$function$;

COMMIT;
