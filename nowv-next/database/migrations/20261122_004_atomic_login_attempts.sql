BEGIN;

CREATE TABLE IF NOT EXISTS public.nowv_login_attempts (
    attempt_key TEXT PRIMARY KEY,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE FUNCTION public.nowv_check_login_lockout(
    p_attempt_key TEXT
)
RETURNS TABLE (
    is_locked BOOLEAN,
    locked_until TIMESTAMPTZ
)
LANGUAGE plpgsql
VOLATILE
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_attempt_key IS NULL
       OR p_attempt_key !~ '^[a-f0-9]{64}$'
    THEN
        RAISE EXCEPTION 'Invalid login attempt key.';
    END IF;

    RETURN QUERY
    SELECT
        COALESCE(a.locked_until > clock_timestamp(), FALSE),
        a.locked_until
    FROM public.nowv_login_attempts AS a
    WHERE a.attempt_key = p_attempt_key;

    IF NOT FOUND THEN
        RETURN QUERY SELECT FALSE, NULL::TIMESTAMPTZ;
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION public.nowv_record_failed_login(
    p_attempt_key TEXT,
    p_max_failures INTEGER DEFAULT 5,
    p_lockout_seconds INTEGER DEFAULT 900
)
RETURNS TIMESTAMPTZ
LANGUAGE plpgsql
VOLATILE
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_now TIMESTAMPTZ := clock_timestamp();
    v_locked_until TIMESTAMPTZ;
BEGIN
    IF p_attempt_key IS NULL
       OR p_attempt_key !~ '^[a-f0-9]{64}$'
    THEN
        RAISE EXCEPTION 'Invalid login attempt key.';
    END IF;

    IF p_max_failures IS NULL
       OR p_max_failures < 1
       OR p_max_failures > 100
       OR p_lockout_seconds IS NULL
       OR p_lockout_seconds < 1
       OR p_lockout_seconds > 86400
    THEN
        RAISE EXCEPTION 'Invalid login protection settings.';
    END IF;

    INSERT INTO public.nowv_login_attempts AS a (
        attempt_key, failed_attempts, locked_until, updated_at
    )
    VALUES (
        p_attempt_key,
        1,
        CASE WHEN p_max_failures = 1
             THEN v_now + make_interval(secs => p_lockout_seconds)
             ELSE NULL
        END,
        v_now
    )
    ON CONFLICT (attempt_key)
    DO UPDATE SET
        failed_attempts = CASE
            WHEN a.locked_until IS NOT NULL
                 AND a.locked_until <= v_now THEN 1
            WHEN a.locked_until IS NOT NULL
                 AND a.locked_until > v_now THEN a.failed_attempts
            ELSE a.failed_attempts + 1
        END,
        locked_until = CASE
            WHEN a.locked_until IS NOT NULL
                 AND a.locked_until > v_now THEN a.locked_until
            WHEN (
                CASE
                    WHEN a.locked_until IS NOT NULL
                         AND a.locked_until <= v_now THEN 1
                    ELSE a.failed_attempts + 1
                END
            ) >= p_max_failures
            THEN v_now + make_interval(secs => p_lockout_seconds)
            ELSE NULL
        END,
        updated_at = v_now
    RETURNING a.locked_until INTO v_locked_until;

    RETURN v_locked_until;
END;
$$;

CREATE OR REPLACE FUNCTION public.nowv_reset_login_attempts(
    p_attempt_key TEXT
)
RETURNS BOOLEAN
LANGUAGE plpgsql
VOLATILE
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_attempt_key IS NULL
       OR p_attempt_key !~ '^[a-f0-9]{64}$'
    THEN
        RAISE EXCEPTION 'Invalid login attempt key.';
    END IF;

    UPDATE public.nowv_login_attempts
    SET failed_attempts = 0,
        locked_until = NULL,
        updated_at = clock_timestamp()
    WHERE attempt_key = p_attempt_key;

    RETURN FOUND;
END;
$$;

REVOKE ALL ON FUNCTION
    public.nowv_check_login_lockout(TEXT) FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_record_failed_login(TEXT, INTEGER, INTEGER) FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_reset_login_attempts(TEXT) FROM PUBLIC;

REVOKE ALL ON TABLE public.nowv_login_attempts FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles
        WHERE rolname IN ('anon', 'authenticated')
    ) THEN
        REVOKE ALL ON TABLE public.nowv_login_attempts
        FROM anon, authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles
        WHERE rolname = 'service_role'
    ) THEN
        GRANT SELECT, INSERT, UPDATE
        ON TABLE public.nowv_login_attempts TO service_role;
    END IF;
END;
$$;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles
        WHERE rolname = 'service_role'
    ) THEN
        GRANT EXECUTE ON FUNCTION
            public.nowv_check_login_lockout(TEXT) TO service_role;

        GRANT EXECUTE ON FUNCTION
            public.nowv_record_failed_login(TEXT, INTEGER, INTEGER)
            TO service_role;

        GRANT EXECUTE ON FUNCTION
            public.nowv_reset_login_attempts(TEXT) TO service_role;
    END IF;
END;
$$;

COMMIT;
