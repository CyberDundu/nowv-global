BEGIN;

-- NowV Messenger
-- Migration 007: Global atomic login admission reservations.
--
-- Serialize admission by attempt_key using the existing login-attempt
-- row as the per-account transaction lock. Never hold a transaction open
-- while application-side Argon2 verification runs.

CREATE TABLE IF NOT EXISTS public.nowv_login_reservations (
    reservation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    attempt_key TEXT NOT NULL
        REFERENCES public.nowv_login_attempts(attempt_key)
        ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    expires_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT nowv_login_reservations_token_format
        CHECK (attempt_key ~ '^[a-f0-9]{64}$'),
    CONSTRAINT nowv_login_reservations_expiry_check
        CHECK (expires_at > created_at)
);

CREATE INDEX IF NOT EXISTS nowv_login_reservations_attempt_expiry_idx
    ON public.nowv_login_reservations (attempt_key, expires_at);

CREATE INDEX IF NOT EXISTS nowv_login_reservations_expiry_idx
    ON public.nowv_login_reservations (expires_at);


-- Atomically reserve one slot in the account's remaining failure budget.
-- At most p_max_failures reservations can be active or completed as failures.

CREATE OR REPLACE FUNCTION public.nowv_reserve_login_attempt(
    p_attempt_key TEXT,
    p_max_failures INTEGER DEFAULT 5,
    p_reservation_seconds INTEGER DEFAULT 120
)
RETURNS TABLE (
    admitted BOOLEAN,
    is_locked BOOLEAN,
    reservation_id UUID,
    retry_after_seconds INTEGER
)
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $function$
DECLARE
    v_now TIMESTAMPTZ;
    v_failed_attempts INTEGER;
    v_locked_until TIMESTAMPTZ;
    v_active_reservations INTEGER;
    v_reservation_id UUID;
    v_retry_after INTEGER;
BEGIN
    IF p_attempt_key IS NULL
       OR p_attempt_key !~ '^[a-f0-9]{64}$'
    THEN
        RAISE EXCEPTION 'Invalid login attempt key.';
    END IF;

    IF p_max_failures IS NULL
       OR p_max_failures < 1
       OR p_max_failures > 100
       OR p_reservation_seconds IS NULL
       OR p_reservation_seconds < 1
       OR p_reservation_seconds > 600
    THEN
        RAISE EXCEPTION 'Invalid login reservation settings.';
    END IF;

    INSERT INTO public.nowv_login_attempts (
        attempt_key,
        failed_attempts
    )
    VALUES (p_attempt_key, 0)
    ON CONFLICT (attempt_key) DO NOTHING;

    -- All admission and completion operations lock this row first.
    SELECT a.failed_attempts, a.locked_until
    INTO v_failed_attempts, v_locked_until
    FROM public.nowv_login_attempts AS a
    WHERE a.attempt_key = p_attempt_key
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Login attempt record unavailable.';
    END IF;

    v_now := clock_timestamp();

    IF v_locked_until IS NOT NULL AND v_locked_until > v_now THEN
        v_retry_after := GREATEST(
            1,
            CEIL(EXTRACT(EPOCH FROM (v_locked_until - v_now)))::INTEGER
        );

        RETURN QUERY
        SELECT FALSE, TRUE, NULL::UUID, v_retry_after;
        RETURN;
    END IF;

    -- Expired lockouts begin a fresh failure budget.
    IF v_locked_until IS NOT NULL THEN
        DELETE FROM public.nowv_login_reservations
        WHERE attempt_key = p_attempt_key;

        v_failed_attempts := 0;

        UPDATE public.nowv_login_attempts
        SET failed_attempts = 0,
            locked_until = NULL,
            updated_at = v_now
        WHERE attempt_key = p_attempt_key;
    END IF;

    -- Opportunistically remove a bounded batch of expired reservations.
    -- SKIP LOCKED avoids waiting on reservations locked by completion.
    WITH expired AS (
        SELECT r.reservation_id
        FROM public.nowv_login_reservations AS r
        WHERE r.attempt_key = p_attempt_key
          AND r.expires_at <= v_now
        ORDER BY r.expires_at
        LIMIT 500
        FOR UPDATE SKIP LOCKED
    )
    DELETE FROM public.nowv_login_reservations AS r
    USING expired AS e
    WHERE r.reservation_id = e.reservation_id;

    SELECT COUNT(*)::INTEGER
    INTO v_active_reservations
    FROM public.nowv_login_reservations AS r
    WHERE r.attempt_key = p_attempt_key
      AND r.expires_at > v_now;

    -- Completed failures plus active reservations cannot exceed the budget.
    IF v_failed_attempts + v_active_reservations >= p_max_failures THEN
        RETURN QUERY
        SELECT FALSE, FALSE, NULL::UUID, 1;
        RETURN;
    END IF;

    INSERT INTO public.nowv_login_reservations (
        attempt_key,
        created_at,
        expires_at
    )
    VALUES (
        p_attempt_key,
        v_now,
        v_now + make_interval(secs => p_reservation_seconds)
    )
    RETURNING nowv_login_reservations.reservation_id
    INTO v_reservation_id;

    RETURN QUERY
    SELECT TRUE, FALSE, v_reservation_id, 0;
END;
$function$;


-- Complete a reservation exactly once.
-- A missing or already-reclaimed reservation cannot change the failure budget.

CREATE OR REPLACE FUNCTION public.nowv_complete_login_attempt(
    p_reservation_id UUID,
    p_succeeded BOOLEAN,
    p_max_failures INTEGER DEFAULT 5,
    p_lockout_seconds INTEGER DEFAULT 900
)
RETURNS TABLE (
    completed BOOLEAN,
    is_locked BOOLEAN,
    failed_attempts INTEGER,
    locked_until TIMESTAMPTZ
)
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $function$
DECLARE
    v_attempt_key TEXT;
    v_expires_at TIMESTAMPTZ;
    v_now TIMESTAMPTZ;
    v_failed_attempts INTEGER;
    v_locked_until TIMESTAMPTZ;
BEGIN
    IF p_reservation_id IS NULL
       OR p_succeeded IS NULL
       OR p_max_failures IS NULL
       OR p_max_failures < 1
       OR p_max_failures > 100
       OR p_lockout_seconds IS NULL
       OR p_lockout_seconds < 1
       OR p_lockout_seconds > 86400
    THEN
        RAISE EXCEPTION 'Invalid login completion parameters.';
    END IF;

    -- Find the account key without locking the reservation.
    SELECT r.attempt_key
    INTO v_attempt_key
    FROM public.nowv_login_reservations AS r
    WHERE r.reservation_id = p_reservation_id;

    IF NOT FOUND THEN
        RETURN QUERY
        SELECT FALSE, FALSE, NULL::INTEGER, NULL::TIMESTAMPTZ;
        RETURN;
    END IF;

    -- Always lock the account row before its reservation.
    SELECT a.failed_attempts, a.locked_until
    INTO v_failed_attempts, v_locked_until
    FROM public.nowv_login_attempts AS a
    WHERE a.attempt_key = v_attempt_key
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY
        SELECT FALSE, FALSE, NULL::INTEGER, NULL::TIMESTAMPTZ;
        RETURN;
    END IF;

    -- Lock and revalidate the exact reservation.
    SELECT r.expires_at
    INTO v_expires_at
    FROM public.nowv_login_reservations AS r
    WHERE r.reservation_id = p_reservation_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY
        SELECT FALSE, FALSE, v_failed_attempts, v_locked_until;
        RETURN;
    END IF;

    v_now := clock_timestamp();

    DELETE FROM public.nowv_login_reservations AS r
    WHERE r.reservation_id = p_reservation_id;

    -- An expired reservation cannot affect authentication state.
    IF v_expires_at <= v_now THEN
        RETURN QUERY
        SELECT FALSE, FALSE, v_failed_attempts, v_locked_until;
        RETURN;
    END IF;

    -- Never allow a concurrent completion to clear an active lockout.
    IF v_locked_until IS NOT NULL AND v_locked_until > v_now THEN
        RETURN QUERY
        SELECT FALSE, TRUE, v_failed_attempts, v_locked_until;
        RETURN;
    END IF;

    IF p_succeeded THEN
        v_failed_attempts := 0;
        v_locked_until := NULL;
    ELSE
        IF v_locked_until IS NOT NULL THEN
            v_failed_attempts := 0;
        END IF;

        v_failed_attempts := v_failed_attempts + 1;

        IF v_failed_attempts >= p_max_failures THEN
            v_locked_until :=
                v_now + make_interval(secs => p_lockout_seconds);
        ELSE
            v_locked_until := NULL;
        END IF;
    END IF;

    UPDATE public.nowv_login_attempts
    SET failed_attempts = v_failed_attempts,
        locked_until = v_locked_until,
        updated_at = v_now
    WHERE attempt_key = v_attempt_key;

    RETURN QUERY
    SELECT
        TRUE,
        COALESCE(v_locked_until > v_now, FALSE),
        v_failed_attempts,
        v_locked_until;
END;
$function$;


-- Protect the new table with RLS and least-privilege grants.

ALTER TABLE public.nowv_login_reservations ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.nowv_login_reservations FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_reserve_login_attempt(TEXT, INTEGER, INTEGER)
FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_complete_login_attempt(UUID, BOOLEAN, INTEGER, INTEGER)
FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'anon'
    ) THEN
        REVOKE ALL ON TABLE public.nowv_login_reservations FROM anon;

        REVOKE ALL ON FUNCTION
            public.nowv_reserve_login_attempt(TEXT, INTEGER, INTEGER)
        FROM anon;

        REVOKE ALL ON FUNCTION
            public.nowv_complete_login_attempt(UUID, BOOLEAN, INTEGER, INTEGER)
        FROM anon;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'authenticated'
    ) THEN
        REVOKE ALL ON TABLE public.nowv_login_reservations FROM authenticated;

        REVOKE ALL ON FUNCTION
            public.nowv_reserve_login_attempt(TEXT, INTEGER, INTEGER)
        FROM authenticated;

        REVOKE ALL ON FUNCTION
            public.nowv_complete_login_attempt(UUID, BOOLEAN, INTEGER, INTEGER)
        FROM authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role'
    ) THEN
        GRANT USAGE ON SCHEMA public TO service_role;

        GRANT SELECT, INSERT, UPDATE
        ON TABLE public.nowv_login_attempts TO service_role;

        REVOKE ALL ON TABLE public.nowv_login_reservations FROM service_role;

        GRANT SELECT, INSERT, DELETE
        ON TABLE public.nowv_login_reservations TO service_role;

        GRANT UPDATE (reservation_id)
        ON TABLE public.nowv_login_reservations TO service_role;

        GRANT EXECUTE ON FUNCTION
            public.nowv_reserve_login_attempt(TEXT, INTEGER, INTEGER)
        TO service_role;

        GRANT EXECUTE ON FUNCTION
            public.nowv_complete_login_attempt(UUID, BOOLEAN, INTEGER, INTEGER)
        TO service_role;
    END IF;
END;
$$;

COMMIT;
