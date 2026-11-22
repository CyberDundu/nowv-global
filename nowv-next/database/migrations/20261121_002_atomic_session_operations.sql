-- NowV Messenger
-- Migration 002: Atomic session authentication, renewal, and revocation.
-- Test against a non-production database before deployment.

BEGIN;

-- Authenticate and renew a session in one atomic UPDATE.
CREATE OR REPLACE FUNCTION public.nowv_authenticate_and_renew_session(
    p_token_hash TEXT,
    p_inactivity_timeout_seconds INTEGER
)
RETURNS TABLE (
    session_id UUID,
    user_id TEXT,
    expires_at TIMESTAMPTZ,
    absolute_expires_at TIMESTAMPTZ
)
LANGUAGE plpgsql
VOLATILE
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_now TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF p_token_hash IS NULL
       OR p_token_hash !~ '^[a-f0-9]{64}$'
    THEN
        RAISE EXCEPTION 'Invalid session token hash.';
    END IF;

    IF p_inactivity_timeout_seconds IS NULL
       OR p_inactivity_timeout_seconds < 1
       OR p_inactivity_timeout_seconds > 2592000
    THEN
        RAISE EXCEPTION 'Invalid session inactivity timeout.';
    END IF;

    RETURN QUERY
    UPDATE public.nowv_user_sessions AS s
    SET
        last_seen_at = v_now,
        expires_at = LEAST(
            v_now + make_interval(secs => p_inactivity_timeout_seconds),
            s.absolute_expires_at
        )
    WHERE s.token_hash = p_token_hash
      AND s.revoked_at IS NULL
      AND s.expires_at > v_now
      AND s.absolute_expires_at > v_now
    RETURNING
        s.id,
        s.user_id,
        s.expires_at,
        s.absolute_expires_at;
END;
$$;


-- Revoke one session, normally the session in the current browser.
CREATE OR REPLACE FUNCTION public.nowv_revoke_session(
    p_token_hash TEXT
)
RETURNS BOOLEAN
LANGUAGE plpgsql
VOLATILE
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_now TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF p_token_hash IS NULL
       OR p_token_hash !~ '^[a-f0-9]{64}$'
    THEN
        RETURN FALSE;
    END IF;

    UPDATE public.nowv_user_sessions AS s
    SET revoked_at = v_now
    WHERE s.token_hash = p_token_hash
      AND s.revoked_at IS NULL;

    RETURN FOUND;
END;
$$;


-- Revoke all sessions belonging to one authenticated account.
CREATE OR REPLACE FUNCTION public.nowv_revoke_all_user_sessions(
    p_user_id TEXT
)
RETURNS INTEGER
LANGUAGE plpgsql
VOLATILE
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_now TIMESTAMPTZ := clock_timestamp();
    v_revoked_count INTEGER;
BEGIN
    IF p_user_id IS NULL OR length(btrim(p_user_id)) = 0 THEN
        RAISE EXCEPTION 'A valid user ID is required.';
    END IF;

    UPDATE public.nowv_user_sessions AS s
    SET revoked_at = v_now
    WHERE s.user_id = btrim(p_user_id)
      AND s.revoked_at IS NULL;

    GET DIAGNOSTICS v_revoked_count = ROW_COUNT;

    RETURN v_revoked_count;
END;
$$;


-- These functions are intended for the trusted backend only.
REVOKE ALL ON FUNCTION
    public.nowv_authenticate_and_renew_session(TEXT, INTEGER)
    FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_revoke_session(TEXT)
    FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_revoke_all_user_sessions(TEXT)
    FROM PUBLIC;


-- Supabase deployments normally provide this role.
-- Keep the migration testable in ordinary local PostgreSQL installations.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_roles
        WHERE rolname = 'service_role'
    ) THEN
        GRANT EXECUTE ON FUNCTION
            public.nowv_authenticate_and_renew_session(TEXT, INTEGER)
            TO service_role;

        GRANT EXECUTE ON FUNCTION
            public.nowv_revoke_session(TEXT)
            TO service_role;

        GRANT EXECUTE ON FUNCTION
            public.nowv_revoke_all_user_sessions(TEXT)
            TO service_role;
    END IF;
END;
$$;

COMMIT;
