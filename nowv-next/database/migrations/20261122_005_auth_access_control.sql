-- NowV Messenger
-- Migration 005: Explicit least-privilege authentication access.
-- Revoke default Supabase public grants and restrict backend access.

BEGIN;

-- Remove all existing table grants, including excessive service_role grants.
REVOKE ALL ON TABLE
    public.nowv_users,
    public.nowv_user_sessions,
    public.nowv_login_attempts
FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON TABLE
            public.nowv_users,
            public.nowv_user_sessions,
            public.nowv_login_attempts
        FROM anon;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON TABLE
            public.nowv_users,
            public.nowv_user_sessions,
            public.nowv_login_attempts
        FROM authenticated;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        REVOKE ALL ON TABLE
            public.nowv_users,
            public.nowv_user_sessions,
            public.nowv_login_attempts
        FROM service_role;

        GRANT USAGE ON SCHEMA public TO service_role;

        GRANT SELECT, INSERT, UPDATE ON TABLE
            public.nowv_users,
            public.nowv_user_sessions,
            public.nowv_login_attempts
        TO service_role;
    END IF;
END;
$$;

-- All sensitive authentication tables use RLS.
ALTER TABLE public.nowv_users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.nowv_user_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.nowv_login_attempts ENABLE ROW LEVEL SECURITY;

-- Remove default PUBLIC execution from all authentication RPCs.
REVOKE ALL ON FUNCTION
    public.nowv_authenticate_and_renew_session(TEXT, INTEGER)
FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_revoke_session(TEXT)
FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_revoke_all_user_sessions(TEXT)
FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_check_login_lockout(TEXT)
FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_record_failed_login(TEXT, INTEGER, INTEGER)
FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_reset_login_attempts(TEXT)
FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON FUNCTION
            public.nowv_authenticate_and_renew_session(TEXT, INTEGER)
        FROM anon;

        REVOKE ALL ON FUNCTION public.nowv_revoke_session(TEXT) FROM anon;
        REVOKE ALL ON FUNCTION public.nowv_revoke_all_user_sessions(TEXT) FROM anon;
        REVOKE ALL ON FUNCTION public.nowv_check_login_lockout(TEXT) FROM anon;
        REVOKE ALL ON FUNCTION
            public.nowv_record_failed_login(TEXT, INTEGER, INTEGER)
        FROM anon;
        REVOKE ALL ON FUNCTION public.nowv_reset_login_attempts(TEXT) FROM anon;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON FUNCTION
            public.nowv_authenticate_and_renew_session(TEXT, INTEGER)
        FROM authenticated;

        REVOKE ALL ON FUNCTION public.nowv_revoke_session(TEXT) FROM authenticated;
        REVOKE ALL ON FUNCTION public.nowv_revoke_all_user_sessions(TEXT) FROM authenticated;
        REVOKE ALL ON FUNCTION public.nowv_check_login_lockout(TEXT) FROM authenticated;
        REVOKE ALL ON FUNCTION
            public.nowv_record_failed_login(TEXT, INTEGER, INTEGER)
        FROM authenticated;
        REVOKE ALL ON FUNCTION public.nowv_reset_login_attempts(TEXT) FROM authenticated;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT EXECUTE ON FUNCTION
            public.nowv_authenticate_and_renew_session(TEXT, INTEGER)
        TO service_role;

        GRANT EXECUTE ON FUNCTION public.nowv_revoke_session(TEXT) TO service_role;
        GRANT EXECUTE ON FUNCTION public.nowv_revoke_all_user_sessions(TEXT) TO service_role;
        GRANT EXECUTE ON FUNCTION public.nowv_check_login_lockout(TEXT) TO service_role;

        GRANT EXECUTE ON FUNCTION
            public.nowv_record_failed_login(TEXT, INTEGER, INTEGER)
        TO service_role;

        GRANT EXECUTE ON FUNCTION public.nowv_reset_login_attempts(TEXT) TO service_role;
    END IF;
END;
$$;

COMMIT;
