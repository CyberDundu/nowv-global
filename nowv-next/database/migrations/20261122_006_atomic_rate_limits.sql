-- NowV Messenger
-- Migration 006: Atomic database-backed request rate limits.

BEGIN;

CREATE TABLE IF NOT EXISTS public.nowv_rate_limits (
    scope TEXT NOT NULL,
    subject_hash TEXT NOT NULL,
    window_started_at TIMESTAMPTZ NOT NULL,
    request_count INTEGER NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (scope, subject_hash),
    CONSTRAINT nowv_rate_limits_scope_check
        CHECK (scope IN ('auth_login', 'auth_register')),
    CONSTRAINT nowv_rate_limits_subject_hash_check
        CHECK (subject_hash ~ '^[a-f0-9]{64}$'),
    CONSTRAINT nowv_rate_limits_count_check
        CHECK (request_count >= 1)
);

ALTER TABLE public.nowv_rate_limits ENABLE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION public.nowv_consume_rate_limit(
    p_scope TEXT,
    p_subject_hash TEXT,
    p_max_requests INTEGER,
    p_window_seconds INTEGER
)
RETURNS TABLE (
    allowed BOOLEAN,
    remaining INTEGER,
    retry_after_seconds INTEGER,
    reset_at TIMESTAMPTZ
)
LANGUAGE plpgsql
VOLATILE
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_now TIMESTAMPTZ;
    v_window_started_at TIMESTAMPTZ;
    v_request_count INTEGER;
    v_inserted_count INTEGER;
    v_reset_at TIMESTAMPTZ;
BEGIN
    IF p_scope IS NULL
       OR p_scope NOT IN ('auth_login', 'auth_register')
       OR p_subject_hash IS NULL
       OR p_subject_hash !~ '^[a-f0-9]{64}$'
       OR p_max_requests IS NULL
       OR p_max_requests < 1
       OR p_max_requests > 10000
       OR p_window_seconds IS NULL
       OR p_window_seconds < 1
       OR p_window_seconds > 86400
    THEN
        RAISE EXCEPTION 'Invalid rate limit parameters.';
    END IF;

    INSERT INTO public.nowv_rate_limits (
        scope,
        subject_hash,
        window_started_at,
        request_count,
        updated_at
    )
    VALUES (
        p_scope,
        p_subject_hash,
        clock_timestamp(),
        1,
        clock_timestamp()
    )
    ON CONFLICT (scope, subject_hash) DO NOTHING;

    GET DIAGNOSTICS v_inserted_count = ROW_COUNT;

    SELECT r.window_started_at, r.request_count
    INTO v_window_started_at, v_request_count
    FROM public.nowv_rate_limits AS r
    WHERE r.scope = p_scope
      AND r.subject_hash = p_subject_hash
    FOR UPDATE;

    v_now := clock_timestamp();

    IF v_window_started_at
       + make_interval(secs => p_window_seconds) <= v_now
    THEN
        v_window_started_at := v_now;
        v_request_count := 1;

        UPDATE public.nowv_rate_limits
        SET window_started_at = v_now,
            request_count = 1,
            updated_at = v_now
        WHERE scope = p_scope
          AND subject_hash = p_subject_hash;

    ELSIF v_inserted_count = 0
          AND v_request_count < p_max_requests + 1 THEN
        v_request_count := v_request_count + 1;

        UPDATE public.nowv_rate_limits
        SET request_count = v_request_count,
            updated_at = v_now
        WHERE scope = p_scope
          AND subject_hash = p_subject_hash;
    END IF;

    v_reset_at :=
        v_window_started_at + make_interval(secs => p_window_seconds);

    RETURN QUERY
    SELECT
        v_request_count <= p_max_requests,
        GREATEST(p_max_requests - v_request_count, 0),
        CASE
            WHEN v_request_count > p_max_requests
            THEN GREATEST(
                1,
                CEIL(EXTRACT(EPOCH FROM (v_reset_at - v_now)))::INTEGER
            )
            ELSE 0
        END,
        v_reset_at;
END;
$$;

REVOKE ALL ON TABLE public.nowv_rate_limits FROM PUBLIC;
REVOKE ALL ON FUNCTION
    public.nowv_consume_rate_limit(TEXT, TEXT, INTEGER, INTEGER)
FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'anon'
    ) THEN
        REVOKE ALL ON TABLE public.nowv_rate_limits FROM anon;
        REVOKE ALL ON FUNCTION
            public.nowv_consume_rate_limit(TEXT, TEXT, INTEGER, INTEGER)
        FROM anon;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'authenticated'
    ) THEN
        REVOKE ALL ON TABLE public.nowv_rate_limits FROM authenticated;
        REVOKE ALL ON FUNCTION
            public.nowv_consume_rate_limit(TEXT, TEXT, INTEGER, INTEGER)
        FROM authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role'
    ) THEN
        REVOKE ALL ON TABLE public.nowv_rate_limits FROM service_role;
        GRANT SELECT, INSERT, UPDATE
            ON TABLE public.nowv_rate_limits TO service_role;

        GRANT EXECUTE ON FUNCTION
            public.nowv_consume_rate_limit(TEXT, TEXT, INTEGER, INTEGER)
        TO service_role;
    END IF;
END;
$$;

COMMIT;
