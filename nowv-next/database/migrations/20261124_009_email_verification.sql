BEGIN;

-- NowV Messenger
-- Migration 009: Email identity and secure email verification.

-- Existing users remain valid with NULL email addresses.
ALTER TABLE public.nowv_users
    ADD COLUMN email TEXT,
    ADD COLUMN email_verified_at TIMESTAMPTZ,
    ADD CONSTRAINT nowv_users_email_lowercase
        CHECK (email IS NULL OR email = LOWER(email)),
    ADD CONSTRAINT nowv_users_email_verified_requires_email
        CHECK (email_verified_at IS NULL OR email IS NOT NULL);

-- Email addresses are unique regardless of letter case.
CREATE UNIQUE INDEX nowv_users_email_unique
    ON public.nowv_users (LOWER(email))
    WHERE email IS NOT NULL;

-- Only SHA-256 hashes of verification tokens are stored.
CREATE TABLE public.nowv_email_verification_tokens (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id TEXT NOT NULL
        REFERENCES public.nowv_users(nowv_id)
        ON DELETE CASCADE,
    token_hash CHAR(64) NOT NULL UNIQUE
        CHECK (token_hash ~ '^[a-f0-9]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    CONSTRAINT nowv_email_verification_expiry_check
        CHECK (expires_at > created_at)
);

CREATE INDEX nowv_email_verification_user_idx
    ON public.nowv_email_verification_tokens (user_id, expires_at);

CREATE INDEX nowv_email_verification_expiry_idx
    ON public.nowv_email_verification_tokens (expires_at);

-- Issue a new token after locking the user row.
-- Issuing a new token invalidates all previous tokens for that user.
CREATE OR REPLACE FUNCTION public.nowv_issue_email_verification(
    p_user_id TEXT,
    p_token_hash TEXT,
    p_ttl_seconds INTEGER DEFAULT 1800
)
RETURNS TABLE (issued BOOLEAN)
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $function$
DECLARE
    v_email TEXT;
    v_verified_at TIMESTAMPTZ;
    v_now TIMESTAMPTZ;
BEGIN
    IF p_user_id IS NULL
       OR length(p_user_id) > 50
       OR p_token_hash IS NULL
       OR p_token_hash !~ '^[a-f0-9]{64}$'
       OR p_ttl_seconds IS NULL
       OR p_ttl_seconds < 60
       OR p_ttl_seconds > 86400
    THEN
        RAISE EXCEPTION 'Invalid email verification parameters.';
    END IF;

    SELECT u.email, u.email_verified_at
    INTO v_email, v_verified_at
    FROM public.nowv_users AS u
    WHERE u.nowv_id = p_user_id
    FOR UPDATE;

    IF NOT FOUND
       OR v_email IS NULL
       OR v_verified_at IS NOT NULL
    THEN
        RETURN QUERY SELECT FALSE;
        RETURN;
    END IF;

    v_now := clock_timestamp();

    DELETE FROM public.nowv_email_verification_tokens AS t
    WHERE t.user_id = p_user_id;

    INSERT INTO public.nowv_email_verification_tokens (
        user_id,
        token_hash,
        created_at,
        expires_at
    )
    VALUES (
        p_user_id,
        p_token_hash,
        v_now,
        v_now + make_interval(secs => p_ttl_seconds)
    );

    RETURN QUERY SELECT TRUE;
END;
$function$;

-- Verify and consume a token atomically.
-- The user row is always locked before the token row.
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

    -- Discover the owner without locking the token.
    SELECT t.user_id
    INTO v_user_id
    FROM public.nowv_email_verification_tokens AS t
    WHERE t.token_hash = p_token_hash;

    IF NOT FOUND THEN
        RETURN QUERY SELECT FALSE, NULL::TEXT;
        RETURN;
    END IF;

    -- Always lock the user before locking their token.
    SELECT u.email, u.email_verified_at
    INTO v_email, v_verified_at
    FROM public.nowv_users AS u
    WHERE u.nowv_id = v_user_id
    FOR UPDATE;

    IF NOT FOUND OR v_email IS NULL OR v_verified_at IS NOT NULL THEN
        RETURN QUERY SELECT FALSE, NULL::TEXT;
        RETURN;
    END IF;

    -- Recheck and lock the exact token.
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

    UPDATE public.nowv_email_verification_tokens
    SET consumed_at = v_now
    WHERE token_hash = p_token_hash;

    -- Invalidate every other outstanding token for this account.
    DELETE FROM public.nowv_email_verification_tokens
    WHERE user_id = v_user_id
      AND token_hash <> p_token_hash;

    RETURN QUERY SELECT TRUE, v_user_id;
END;
$function$;

-- Restrict direct access to verification records.
ALTER TABLE public.nowv_email_verification_tokens ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE
    public.nowv_email_verification_tokens
FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_issue_email_verification(TEXT, TEXT, INTEGER)
FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_consume_email_verification(TEXT)
FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON TABLE
            public.nowv_email_verification_tokens
        FROM anon;

        REVOKE ALL ON FUNCTION
            public.nowv_issue_email_verification(TEXT, TEXT, INTEGER)
        FROM anon;

        REVOKE ALL ON FUNCTION
            public.nowv_consume_email_verification(TEXT)
        FROM anon;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'authenticated'
    ) THEN
        REVOKE ALL ON TABLE
            public.nowv_email_verification_tokens
        FROM authenticated;

        REVOKE ALL ON FUNCTION
            public.nowv_issue_email_verification(TEXT, TEXT, INTEGER)
        FROM authenticated;

        REVOKE ALL ON FUNCTION
            public.nowv_consume_email_verification(TEXT)
        FROM authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role'
    ) THEN
        GRANT SELECT, INSERT, UPDATE, DELETE
            ON TABLE public.nowv_email_verification_tokens
            TO service_role;

        GRANT EXECUTE ON FUNCTION
            public.nowv_issue_email_verification(TEXT, TEXT, INTEGER)
            TO service_role;

        GRANT EXECUTE ON FUNCTION
            public.nowv_consume_email_verification(TEXT)
            TO service_role;
    END IF;
END;
$$;

COMMIT;
