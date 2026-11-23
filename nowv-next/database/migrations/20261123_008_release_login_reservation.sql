BEGIN;

-- NowV Messenger
-- Migration 008: Safely release unfinished login reservations.

CREATE OR REPLACE FUNCTION public.nowv_release_login_attempt(
    p_reservation_id UUID
)
RETURNS TABLE (released BOOLEAN)
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $function$
DECLARE
    v_attempt_key TEXT;
BEGIN
    IF p_reservation_id IS NULL THEN
        RAISE EXCEPTION 'Invalid login reservation ID.';
    END IF;

    -- Discover the account key without locking the reservation.
    SELECT r.attempt_key
    INTO v_attempt_key
    FROM public.nowv_login_reservations AS r
    WHERE r.reservation_id = p_reservation_id;

    IF NOT FOUND THEN
        RETURN QUERY SELECT FALSE;
        RETURN;
    END IF;

    -- Preserve the account-row-before-reservation lock order.
    PERFORM 1
    FROM public.nowv_login_attempts AS a
    WHERE a.attempt_key = v_attempt_key
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT FALSE;
        RETURN;
    END IF;

    -- Recheck and lock the exact reservation.
    PERFORM 1
    FROM public.nowv_login_reservations AS r
    WHERE r.reservation_id = p_reservation_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT FALSE;
        RETURN;
    END IF;

    DELETE FROM public.nowv_login_reservations AS r
    WHERE r.reservation_id = p_reservation_id;

    RETURN QUERY SELECT TRUE;
END;
$function$;

REVOKE ALL ON FUNCTION
    public.nowv_release_login_attempt(UUID)
FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'anon'
    ) THEN
        REVOKE ALL ON FUNCTION
            public.nowv_release_login_attempt(UUID)
        FROM anon;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'authenticated'
    ) THEN
        REVOKE ALL ON FUNCTION
            public.nowv_release_login_attempt(UUID)
        FROM authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role'
    ) THEN
        GRANT EXECUTE ON FUNCTION
            public.nowv_release_login_attempt(UUID)
        TO service_role;
    END IF;
END;
$$;

COMMIT;
