BEGIN;

-- Persistent one-to-one voice and video call lifecycle.
CREATE TABLE public.nowv_calls (
    call_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL,
    caller_id TEXT NOT NULL,
    recipient_id TEXT NOT NULL,
    call_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ringing',
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    expires_at TIMESTAMPTZ NOT NULL,
    accepted_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,

    CONSTRAINT nowv_calls_distinct_participants
        CHECK (caller_id <> recipient_id),

    CONSTRAINT nowv_calls_type_valid
        CHECK (call_type IN ('voice', 'video')),

    CONSTRAINT nowv_calls_status_valid
        CHECK (status IN (
            'ringing', 'accepted', 'rejected',
            'cancelled', 'missed', 'ended'
        )),

    CONSTRAINT nowv_calls_expiry_valid
        CHECK (expires_at > created_at),

    CONSTRAINT nowv_calls_timestamps_valid
        CHECK (
            (
                status = 'ringing'
                AND accepted_at IS NULL
                AND ended_at IS NULL
            )
            OR (
                status = 'accepted'
                AND accepted_at IS NOT NULL
                AND ended_at IS NULL
            )
            OR (
                status IN ('rejected', 'cancelled', 'missed')
                AND accepted_at IS NULL
                AND ended_at IS NOT NULL
            )
            OR (
                status = 'ended'
                AND accepted_at IS NOT NULL
                AND ended_at IS NOT NULL
                AND ended_at >= accepted_at
            )
        ),

    CONSTRAINT nowv_calls_caller_membership
        FOREIGN KEY (conversation_id, caller_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE,

    CONSTRAINT nowv_calls_recipient_membership
        FOREIGN KEY (conversation_id, recipient_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE
);

-- A direct conversation can have only one ringing or accepted call.
CREATE UNIQUE INDEX nowv_calls_one_active_per_conversation_idx
    ON public.nowv_calls (conversation_id)
    WHERE status IN ('ringing', 'accepted');

CREATE INDEX nowv_calls_recipient_incoming_idx
    ON public.nowv_calls (recipient_id, created_at DESC)
    WHERE status = 'ringing';

CREATE INDEX nowv_calls_conversation_history_idx
    ON public.nowv_calls (conversation_id, created_at DESC, call_id DESC);

ALTER TABLE public.nowv_calls ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.nowv_calls FROM PUBLIC;

-- The application accesses this table only through its trusted backend.
DO $privileges$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON TABLE public.nowv_calls FROM anon;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON TABLE public.nowv_calls FROM authenticated;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        REVOKE ALL ON TABLE public.nowv_calls FROM service_role;
        GRANT SELECT, INSERT, UPDATE
            ON TABLE public.nowv_calls TO service_role;
    END IF;
END;
$privileges$;


-- Create a call after locking its conversation row.
-- The recipient is derived from the stored conversation participants.
CREATE OR REPLACE FUNCTION public.nowv_create_call(
    p_user_id TEXT,
    p_conversation_id UUID,
    p_call_type TEXT
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_conversation public.nowv_conversations%ROWTYPE;
    v_recipient_id TEXT;
    v_call public.nowv_calls%ROWTYPE;
    v_now TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF p_user_id IS NULL
       OR btrim(p_user_id) = ''
       OR p_conversation_id IS NULL
       OR p_call_type IS NULL
       OR p_call_type NOT IN ('voice', 'video')
    THEN
        RAISE EXCEPTION 'Invalid call request.'
            USING ERRCODE = '22023';
    END IF;

    SELECT *
      INTO v_conversation
      FROM public.nowv_conversations
     WHERE conversation_id = p_conversation_id
     FOR UPDATE;

    IF NOT FOUND
       OR p_user_id NOT IN (
           v_conversation.direct_user_low,
           v_conversation.direct_user_high
       )
    THEN
        RAISE EXCEPTION 'Conversation not found.'
            USING ERRCODE = 'P0002';
    END IF;

    IF NOT EXISTS (
        SELECT 1
          FROM public.nowv_conversation_participants
         WHERE conversation_id = p_conversation_id
           AND user_id = p_user_id
    ) THEN
        RAISE EXCEPTION 'Conversation not found.'
            USING ERRCODE = 'P0002';
    END IF;

    IF p_user_id = v_conversation.direct_user_low THEN
        v_recipient_id := v_conversation.direct_user_high;
    ELSE
        v_recipient_id := v_conversation.direct_user_low;
    END IF;

    IF NOT EXISTS (
        SELECT 1
          FROM public.nowv_conversation_participants
         WHERE conversation_id = p_conversation_id
           AND user_id = v_recipient_id
    ) THEN
        RAISE EXCEPTION 'Conversation not found.'
            USING ERRCODE = 'P0002';
    END IF;

    -- Expire an unanswered invitation before attempting a new call.
    UPDATE public.nowv_calls
       SET status = 'missed',
           ended_at = v_now
     WHERE conversation_id = p_conversation_id
       AND status = 'ringing'
       AND expires_at <= v_now;

    IF EXISTS (
        SELECT 1
          FROM public.nowv_calls
         WHERE conversation_id = p_conversation_id
           AND status IN ('ringing', 'accepted')
    ) THEN
        RAISE EXCEPTION 'A call is already active.'
            USING ERRCODE = '55000';
    END IF;

    INSERT INTO public.nowv_calls (
        conversation_id,
        caller_id,
        recipient_id,
        call_type,
        status,
        created_at,
        expires_at
    )
    VALUES (
        p_conversation_id,
        p_user_id,
        v_recipient_id,
        p_call_type,
        'ringing',
        v_now,
        v_now + INTERVAL '45 seconds'
    )
    RETURNING * INTO v_call;

    RETURN to_jsonb(v_call);
END;
$$;


-- Accept, reject, cancel or end a call atomically.
CREATE OR REPLACE FUNCTION public.nowv_transition_call(
    p_user_id TEXT,
    p_call_id UUID,
    p_action TEXT
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_call public.nowv_calls%ROWTYPE;
    v_now TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF p_user_id IS NULL
       OR btrim(p_user_id) = ''
       OR p_call_id IS NULL
       OR p_action IS NULL
       OR p_action NOT IN ('accept', 'reject', 'cancel', 'end')
    THEN
        RAISE EXCEPTION 'Invalid call action.'
            USING ERRCODE = '22023';
    END IF;

    SELECT *
      INTO v_call
      FROM public.nowv_calls
     WHERE call_id = p_call_id
     FOR UPDATE;

    IF NOT FOUND
       OR p_user_id NOT IN (v_call.caller_id, v_call.recipient_id)
    THEN
        RAISE EXCEPTION 'Call not found.'
            USING ERRCODE = 'P0002';
    END IF;

    -- The recipient's polling and response requests both expire calls.
    IF v_call.status = 'ringing' AND v_call.expires_at <= v_now THEN
        UPDATE public.nowv_calls
           SET status = 'missed',
               ended_at = v_now
         WHERE call_id = p_call_id
        RETURNING * INTO v_call;

        RETURN to_jsonb(v_call);
    END IF;

    IF p_action = 'accept' THEN
        IF p_user_id <> v_call.recipient_id THEN
            RAISE EXCEPTION 'Call not found.'
                USING ERRCODE = 'P0002';
        END IF;

        -- Make repeated acceptance requests idempotent.
        IF v_call.status = 'accepted' THEN
            RETURN to_jsonb(v_call);
        END IF;

        IF v_call.status <> 'ringing' THEN
            RAISE EXCEPTION 'Call is no longer ringing.'
                USING ERRCODE = '55000';
        END IF;

        UPDATE public.nowv_calls
           SET status = 'accepted',
               accepted_at = v_now
         WHERE call_id = p_call_id
        RETURNING * INTO v_call;

    ELSIF p_action = 'reject' THEN
        IF p_user_id <> v_call.recipient_id THEN
            RAISE EXCEPTION 'Call not found.'
                USING ERRCODE = 'P0002';
        END IF;

        IF v_call.status = 'rejected' THEN
            RETURN to_jsonb(v_call);
        END IF;

        IF v_call.status <> 'ringing' THEN
            RAISE EXCEPTION 'Call cannot be rejected.'
                USING ERRCODE = '55000';
        END IF;

        UPDATE public.nowv_calls
           SET status = 'rejected',
               ended_at = v_now
         WHERE call_id = p_call_id
        RETURNING * INTO v_call;

    ELSIF p_action = 'cancel' THEN
        IF p_user_id <> v_call.caller_id THEN
            RAISE EXCEPTION 'Call not found.'
                USING ERRCODE = 'P0002';
        END IF;

        IF v_call.status = 'cancelled' THEN
            RETURN to_jsonb(v_call);
        END IF;

        IF v_call.status <> 'ringing' THEN
            RAISE EXCEPTION 'Call cannot be cancelled.'
                USING ERRCODE = '55000';
        END IF;

        UPDATE public.nowv_calls
           SET status = 'cancelled',
               ended_at = v_now
         WHERE call_id = p_call_id
        RETURNING * INTO v_call;

    ELSIF p_action = 'end' THEN
        IF v_call.status = 'ended' THEN
            RETURN to_jsonb(v_call);
        END IF;

        IF v_call.status <> 'accepted' THEN
            RAISE EXCEPTION 'Call is not accepted.'
                USING ERRCODE = '55000';
        END IF;

        UPDATE public.nowv_calls
           SET status = 'ended',
               ended_at = v_now
         WHERE call_id = p_call_id
        RETURNING * INTO v_call;
    END IF;

    RETURN to_jsonb(v_call);
END;
$$;


-- Retrieve unanswered invitations for the authenticated recipient.
-- Polling also marks expired invitations as missed.
CREATE OR REPLACE FUNCTION public.nowv_list_incoming_calls(
    p_user_id TEXT
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_now TIMESTAMPTZ := clock_timestamp();
    v_result JSONB;
BEGIN
    IF p_user_id IS NULL OR btrim(p_user_id) = '' THEN
        RAISE EXCEPTION 'Invalid user.'
            USING ERRCODE = '22023';
    END IF;

    UPDATE public.nowv_calls
       SET status = 'missed',
           ended_at = v_now
     WHERE recipient_id = p_user_id
       AND status = 'ringing'
       AND expires_at <= v_now;

    SELECT COALESCE(
        jsonb_agg(
            jsonb_build_object(
                'call_id', c.call_id,
                'conversation_id', c.conversation_id,
                'caller_id', c.caller_id,
                'caller_username', u.username,
                'caller_display_name', u.display_name,
                'call_type', c.call_type,
                'status', c.status,
                'created_at', c.created_at,
                'expires_at', c.expires_at
            )
            ORDER BY c.created_at
        ),
        '[]'::jsonb
    )
      INTO v_result
      FROM public.nowv_calls AS c
      JOIN public.nowv_users AS u
        ON u.nowv_id = c.caller_id
     WHERE c.recipient_id = p_user_id
       AND c.status = 'ringing'
       AND c.expires_at > v_now;

    RETURN v_result;
END;
$$;


-- Keep all call RPCs available only to the trusted backend.
REVOKE ALL ON FUNCTION public.nowv_create_call(TEXT, UUID, TEXT)
    FROM PUBLIC;
REVOKE ALL ON FUNCTION public.nowv_transition_call(TEXT, UUID, TEXT)
    FROM PUBLIC;
REVOKE ALL ON FUNCTION public.nowv_list_incoming_calls(TEXT)
    FROM PUBLIC;

DO $privileges$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON FUNCTION
            public.nowv_create_call(TEXT, UUID, TEXT) FROM anon;
        REVOKE ALL ON FUNCTION
            public.nowv_transition_call(TEXT, UUID, TEXT) FROM anon;
        REVOKE ALL ON FUNCTION
            public.nowv_list_incoming_calls(TEXT) FROM anon;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON FUNCTION
            public.nowv_create_call(TEXT, UUID, TEXT) FROM authenticated;
        REVOKE ALL ON FUNCTION
            public.nowv_transition_call(TEXT, UUID, TEXT) FROM authenticated;
        REVOKE ALL ON FUNCTION
            public.nowv_list_incoming_calls(TEXT) FROM authenticated;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT EXECUTE ON FUNCTION
            public.nowv_create_call(TEXT, UUID, TEXT) TO service_role;
        GRANT EXECUTE ON FUNCTION
            public.nowv_transition_call(TEXT, UUID, TEXT) TO service_role;
        GRANT EXECUTE ON FUNCTION
            public.nowv_list_incoming_calls(TEXT) TO service_role;
    END IF;
END;
$privileges$;

COMMENT ON TABLE public.nowv_calls IS
    'Private one-to-one voice and video call invitations and lifecycle history.';

COMMIT;
