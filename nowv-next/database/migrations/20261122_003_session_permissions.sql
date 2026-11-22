-- NowV Messenger
-- Migration 003: Explicit session-table permissions.
-- Apply only after migrations 001 and 002 have been tested.

BEGIN;

REVOKE ALL ON TABLE public.nowv_user_sessions FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'anon'
    ) THEN
        EXECUTE 'REVOKE ALL ON TABLE public.nowv_user_sessions FROM anon';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'authenticated'
    ) THEN
        EXECUTE 'REVOKE ALL ON TABLE public.nowv_user_sessions FROM authenticated';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role'
    ) THEN
        EXECUTE 'GRANT USAGE ON SCHEMA public TO service_role';
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE public.nowv_user_sessions TO service_role';

        EXECUTE 'GRANT EXECUTE ON FUNCTION public.nowv_authenticate_and_renew_session(TEXT, INTEGER) TO service_role';
        EXECUTE 'GRANT EXECUTE ON FUNCTION public.nowv_revoke_session(TEXT) TO service_role';
        EXECUTE 'GRANT EXECUTE ON FUNCTION public.nowv_revoke_all_user_sessions(TEXT) TO service_role';
    END IF;
END;
$$;

COMMIT;
