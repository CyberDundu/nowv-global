BEGIN;

CREATE OR REPLACE FUNCTION
    public.nowv_get_or_create_direct_conversation(
        p_user_id TEXT,
        p_other_user_id TEXT
    )
RETURNS TABLE (
    conversation_id UUID,
    created BOOLEAN
)
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $function$
DECLARE
    v_low TEXT;
    v_high TEXT;
    v_conversation_id UUID;
    v_created BOOLEAN := FALSE;
BEGIN
    IF p_user_id IS NULL
        OR p_other_user_id IS NULL
        OR p_user_id = p_other_user_id
    THEN
        RAISE EXCEPTION
            'Invalid direct conversation participants.'
            USING ERRCODE = '22023';
    END IF;

    -- Both accounts must exist.
    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_users AS u
        WHERE u.nowv_id = p_user_id
    ) OR NOT EXISTS (
        SELECT 1
        FROM public.nowv_users AS u
        WHERE u.nowv_id = p_other_user_id
    ) THEN
        RAISE EXCEPTION
            'Conversation participant not found.'
            USING ERRCODE = '23503';
    END IF;

    -- Canonical ordering ensures both users resolve to one pair.
    v_low := LEAST(p_user_id, p_other_user_id);
    v_high := GREATEST(p_user_id, p_other_user_id);

    INSERT INTO public.nowv_conversations (
        direct_user_low,
        direct_user_high
    )
    VALUES (
        v_low,
        v_high
    )
    ON CONFLICT ON CONSTRAINT nowv_conversations_direct_pair_unique
    DO NOTHING
    RETURNING nowv_conversations.conversation_id
    INTO v_conversation_id;

    IF v_conversation_id IS NOT NULL THEN
        v_created := TRUE;
    ELSE
        SELECT c.conversation_id
        INTO v_conversation_id
        FROM public.nowv_conversations AS c
        WHERE c.direct_user_low = v_low
          AND c.direct_user_high = v_high;

        IF v_conversation_id IS NULL THEN
            RAISE EXCEPTION
                'Could not retrieve direct conversation.';
        END IF;
    END IF;

    -- Ensure both participant records exist.
    -- Use the named primary key to avoid ambiguity with the
    -- conversation_id output variable of this function.
    INSERT INTO public.nowv_conversation_participants (
        conversation_id,
        user_id
    )
    VALUES
        (v_conversation_id, v_low),
        (v_conversation_id, v_high)
    ON CONFLICT ON CONSTRAINT nowv_conversation_participants_pkey
    DO NOTHING;

    RETURN QUERY
        SELECT v_conversation_id, v_created;
END;
$function$;

-- Preserve the RPC's service-role-only execution policy.
REVOKE ALL ON FUNCTION
    public.nowv_get_or_create_direct_conversation(TEXT, TEXT)
FROM PUBLIC;

DO $permissions$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_roles WHERE rolname = 'anon'
    ) THEN
        REVOKE ALL ON FUNCTION
            public.nowv_get_or_create_direct_conversation(TEXT, TEXT)
        FROM anon;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_roles WHERE rolname = 'authenticated'
    ) THEN
        REVOKE ALL ON FUNCTION
            public.nowv_get_or_create_direct_conversation(TEXT, TEXT)
        FROM authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_roles WHERE rolname = 'service_role'
    ) THEN
        GRANT EXECUTE ON FUNCTION
            public.nowv_get_or_create_direct_conversation(TEXT, TEXT)
        TO service_role;
    END IF;
END;
$permissions$;

COMMIT;
