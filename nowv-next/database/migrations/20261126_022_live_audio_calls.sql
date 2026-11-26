-- NowV Messenger
-- Migration 022: Private one-to-one live audio call storage.

BEGIN;

CREATE TABLE public.nowv_calls (
    call_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL,
    caller_id TEXT NOT NULL,
    callee_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ringing',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL DEFAULT now() + INTERVAL '45 seconds',
    accepted_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,

    CONSTRAINT nowv_calls_distinct_participants
        CHECK (caller_id <> callee_id),

    CONSTRAINT nowv_calls_valid_status
        CHECK (
            status IN (
                'ringing',
                'accepted',
                'rejected',
                'ended',
                'missed',
                'cancelled'
            )
        ),

    CONSTRAINT nowv_calls_caller_membership
        FOREIGN KEY (conversation_id, caller_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE,

    CONSTRAINT nowv_calls_callee_membership
        FOREIGN KEY (conversation_id, callee_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE,

    CONSTRAINT nowv_calls_id_conversation_unique
        UNIQUE (call_id, conversation_id)
);

-- At most one ringing or accepted call per conversation.
CREATE UNIQUE INDEX nowv_calls_one_active_per_conversation
    ON public.nowv_calls (conversation_id)
    WHERE status IN ('ringing', 'accepted');

CREATE INDEX nowv_calls_callee_incoming_idx
    ON public.nowv_calls (callee_id, created_at DESC)
    WHERE status = 'ringing';

CREATE INDEX nowv_calls_caller_recent_idx
    ON public.nowv_calls (caller_id, created_at DESC);

CREATE TABLE public.nowv_call_signals (
    signal_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    call_id UUID NOT NULL,
    conversation_id UUID NOT NULL,
    sender_id TEXT NOT NULL,
    recipient_id TEXT NOT NULL,
    signal_type TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_call_signals_valid_type
        CHECK (
            signal_type IN (
                'offer',
                'answer',
                'ice_candidate'
            )
        ),

    CONSTRAINT nowv_call_signals_distinct_participants
        CHECK (sender_id <> recipient_id),

    CONSTRAINT nowv_call_signals_payload_object
        CHECK (jsonb_typeof(payload) = 'object'),

    CONSTRAINT nowv_call_signals_payload_size
        CHECK (octet_length(payload::TEXT) <= 16000),

    CONSTRAINT nowv_call_signals_call_membership
        FOREIGN KEY (call_id, conversation_id)
        REFERENCES public.nowv_calls (call_id, conversation_id)
        ON DELETE CASCADE,

    CONSTRAINT nowv_call_signals_sender_membership
        FOREIGN KEY (conversation_id, sender_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE,

    CONSTRAINT nowv_call_signals_recipient_membership
        FOREIGN KEY (conversation_id, recipient_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE
);

CREATE INDEX nowv_call_signals_recipient_cursor_idx
    ON public.nowv_call_signals
        (call_id, recipient_id, signal_id);

ALTER TABLE public.nowv_calls ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.nowv_call_signals ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE
    public.nowv_calls,
    public.nowv_call_signals
FROM PUBLIC;

REVOKE ALL ON SEQUENCE
    public.nowv_call_signals_signal_id_seq
FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON TABLE
            public.nowv_calls,
            public.nowv_call_signals
        FROM anon;

        REVOKE ALL ON SEQUENCE
            public.nowv_call_signals_signal_id_seq
        FROM anon;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_roles WHERE rolname = 'authenticated'
    ) THEN
        REVOKE ALL ON TABLE
            public.nowv_calls,
            public.nowv_call_signals
        FROM authenticated;

        REVOKE ALL ON SEQUENCE
            public.nowv_call_signals_signal_id_seq
        FROM authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_roles WHERE rolname = 'service_role'
    ) THEN
        REVOKE ALL ON TABLE
            public.nowv_calls,
            public.nowv_call_signals
        FROM service_role;

        REVOKE ALL ON SEQUENCE
            public.nowv_call_signals_signal_id_seq
        FROM service_role;

        GRANT SELECT ON TABLE
            public.nowv_calls,
            public.nowv_call_signals
        TO service_role;
    END IF;
END;
$$;

COMMENT ON TABLE public.nowv_calls IS
    'Private one-to-one live audio call sessions. State transitions are performed by trusted backend operations.';

COMMENT ON TABLE public.nowv_call_signals IS
    'Private WebRTC offer, answer and ICE signalling events. Payloads are untrusted client input.';

-- Trusted backend operation: create a one-to-one call.
CREATE OR REPLACE FUNCTION public.nowv_create_audio_call(
    p_conversation_id UUID,
    p_caller_id TEXT,
    p_callee_id TEXT
)
RETURNS TABLE (
    call_id UUID,
    status TEXT,
    created_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ
)
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_call public.nowv_calls%ROWTYPE;
BEGIN
    IF p_conversation_id IS NULL
       OR p_caller_id IS NULL
       OR p_callee_id IS NULL
       OR p_caller_id = p_callee_id
    THEN
        RAISE EXCEPTION 'Invalid call participants.';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_conversations AS c
        WHERE c.conversation_id = p_conversation_id
          AND (
              (c.direct_user_low = p_caller_id
               AND c.direct_user_high = p_callee_id)
              OR
              (c.direct_user_low = p_callee_id
               AND c.direct_user_high = p_caller_id)
          )
    ) THEN
        RAISE EXCEPTION 'Call participants do not match conversation.';
    END IF;

    INSERT INTO public.nowv_calls (
        conversation_id,
        caller_id,
        callee_id,
        expires_at
    )
    VALUES (
        p_conversation_id,
        p_caller_id,
        p_callee_id,
        clock_timestamp() + INTERVAL '45 seconds'
    )
    RETURNING * INTO v_call;

    RETURN QUERY
    SELECT v_call.call_id, v_call.status,
           v_call.created_at, v_call.expires_at;
EXCEPTION
    WHEN unique_violation THEN
        RAISE EXCEPTION 'An active call already exists in this conversation.';
END;
$function$;


-- Trusted backend operation: atomically transition a call.
CREATE OR REPLACE FUNCTION public.nowv_transition_audio_call(
    p_call_id UUID,
    p_actor_id TEXT,
    p_action TEXT
)
RETURNS TABLE (
    succeeded BOOLEAN,
    resulting_status TEXT
)
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_call public.nowv_calls%ROWTYPE;
    v_next_status TEXT;
    v_now TIMESTAMPTZ;
BEGIN
    IF p_call_id IS NULL
       OR p_actor_id IS NULL
       OR p_action IS NULL
       OR p_action NOT IN ('accept', 'reject', 'cancel', 'end')
    THEN
        RAISE EXCEPTION 'Invalid call transition.';
    END IF;

    SELECT *
    INTO v_call
    FROM public.nowv_calls AS c
    WHERE c.call_id = p_call_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT FALSE, NULL::TEXT;
        RETURN;
    END IF;

    v_now := clock_timestamp();

    IF p_actor_id NOT IN (v_call.caller_id, v_call.callee_id) THEN
        RAISE EXCEPTION 'User is not a call participant.';
    END IF;

    IF v_call.status = 'ringing'
       AND v_call.expires_at <= v_now
    THEN
        UPDATE public.nowv_calls AS c
        SET status = 'missed',
            ended_at = v_now
        WHERE c.call_id = p_call_id;

        RETURN QUERY SELECT FALSE, 'missed'::TEXT;
        RETURN;
    END IF;

    IF p_action IN ('accept', 'reject') THEN
        IF p_actor_id <> v_call.callee_id
           OR v_call.status <> 'ringing'
        THEN
            RETURN QUERY SELECT FALSE, v_call.status;
            RETURN;
        END IF;

        v_next_status :=
            CASE p_action
                WHEN 'accept' THEN 'accepted'
                ELSE 'rejected'
            END;

    ELSIF p_action = 'cancel' THEN
        IF p_actor_id <> v_call.caller_id
           OR v_call.status <> 'ringing'
        THEN
            RETURN QUERY SELECT FALSE, v_call.status;
            RETURN;
        END IF;

        v_next_status := 'cancelled';

    ELSE
        IF v_call.status <> 'accepted' THEN
            RETURN QUERY SELECT FALSE, v_call.status;
            RETURN;
        END IF;

        v_next_status := 'ended';
    END IF;

    UPDATE public.nowv_calls AS c
    SET status = v_next_status,
        accepted_at = CASE
            WHEN v_next_status = 'accepted' THEN v_now
            ELSE c.accepted_at
        END,
        ended_at = CASE
            WHEN v_next_status IN ('rejected', 'cancelled', 'ended')
                THEN v_now
            ELSE c.ended_at
        END
    WHERE c.call_id = p_call_id;

    RETURN QUERY SELECT TRUE, v_next_status;
END;
$function$;


-- Trusted backend operation: validate and enqueue WebRTC signalling.
-- Recipient is derived from the call record, never supplied by the client.
CREATE OR REPLACE FUNCTION public.nowv_send_audio_signal(
    p_call_id UUID,
    p_sender_id TEXT,
    p_signal_type TEXT,
    p_payload JSONB
)
RETURNS BIGINT
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = pg_catalog
AS $function$
DECLARE
    v_call public.nowv_calls%ROWTYPE;
    v_recipient_id TEXT;
    v_signal_id BIGINT;
    v_now TIMESTAMPTZ;
BEGIN
    IF p_call_id IS NULL
       OR p_sender_id IS NULL
       OR p_signal_type IS NULL
       OR p_signal_type NOT IN ('offer', 'answer', 'ice_candidate')
       OR p_payload IS NULL
       OR jsonb_typeof(p_payload) <> 'object'
       OR octet_length(p_payload::TEXT) > 16000
    THEN
        RAISE EXCEPTION 'Invalid call signalling payload.';
    END IF;

    IF p_signal_type IN ('offer', 'answer') THEN
        IF jsonb_typeof(p_payload->'sdp') IS DISTINCT FROM 'string'
           OR char_length(p_payload->>'sdp') NOT BETWEEN 1 AND 12000
        THEN
            RAISE EXCEPTION 'Invalid session description.';
        END IF;
    ELSIF jsonb_typeof(p_payload->'candidate') IS DISTINCT FROM 'string'
       OR char_length(p_payload->>'candidate') NOT BETWEEN 1 AND 4000
    THEN
        RAISE EXCEPTION 'Invalid ICE candidate.';
    END IF;

    SELECT *
    INTO v_call
    FROM public.nowv_calls AS c
    WHERE c.call_id = p_call_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Call not found.';
    END IF;

    v_now := clock_timestamp();

    IF p_sender_id = v_call.caller_id THEN
        v_recipient_id := v_call.callee_id;
    ELSIF p_sender_id = v_call.callee_id THEN
        v_recipient_id := v_call.caller_id;
    ELSE
        RAISE EXCEPTION 'User is not a call participant.';
    END IF;

    IF v_call.status = 'ringing'
       AND v_call.expires_at <= v_now
    THEN
        UPDATE public.nowv_calls AS c
        SET status = 'missed',
            ended_at = v_now
        WHERE c.call_id = p_call_id;

        RETURN NULL;
    END IF;

    IF p_signal_type = 'offer'
       AND (
           p_sender_id <> v_call.caller_id
           OR v_call.status <> 'ringing'
       )
    THEN
        RAISE EXCEPTION 'Offer is not valid in this call state.';
    END IF;

    IF p_signal_type = 'answer'
       AND (
           p_sender_id <> v_call.callee_id
           OR v_call.status <> 'accepted'
       )
    THEN
        RAISE EXCEPTION 'Answer is not valid in this call state.';
    END IF;

    IF p_signal_type = 'ice_candidate'
       AND NOT (
           v_call.status = 'accepted'
           OR (
               v_call.status = 'ringing'
               AND p_sender_id = v_call.caller_id
           )
       )
    THEN
        RAISE EXCEPTION 'ICE candidate is not valid in this call state.';
    END IF;

    INSERT INTO public.nowv_call_signals (
        call_id,
        conversation_id,
        sender_id,
        recipient_id,
        signal_type,
        payload
    )
    VALUES (
        v_call.call_id,
        v_call.conversation_id,
        p_sender_id,
        v_recipient_id,
        p_signal_type,
        p_payload
    )
    RETURNING signal_id INTO v_signal_id;

    RETURN v_signal_id;
END;
$function$;


-- RPCs are callable only through the trusted backend service role.
REVOKE ALL ON FUNCTION
    public.nowv_create_audio_call(UUID, TEXT, TEXT)
FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_transition_audio_call(UUID, TEXT, TEXT)
FROM PUBLIC;

REVOKE ALL ON FUNCTION
    public.nowv_send_audio_signal(UUID, TEXT, TEXT, JSONB)
FROM PUBLIC;

DO $permissions$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'anon'
    ) THEN
        REVOKE ALL ON FUNCTION
            public.nowv_create_audio_call(UUID, TEXT, TEXT)
        FROM anon;
        REVOKE ALL ON FUNCTION
            public.nowv_transition_audio_call(UUID, TEXT, TEXT)
        FROM anon;
        REVOKE ALL ON FUNCTION
            public.nowv_send_audio_signal(UUID, TEXT, TEXT, JSONB)
        FROM anon;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'authenticated'
    ) THEN
        REVOKE ALL ON FUNCTION
            public.nowv_create_audio_call(UUID, TEXT, TEXT)
        FROM authenticated;
        REVOKE ALL ON FUNCTION
            public.nowv_transition_audio_call(UUID, TEXT, TEXT)
        FROM authenticated;
        REVOKE ALL ON FUNCTION
            public.nowv_send_audio_signal(UUID, TEXT, TEXT, JSONB)
        FROM authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role'
    ) THEN
        GRANT EXECUTE ON FUNCTION
            public.nowv_create_audio_call(UUID, TEXT, TEXT)
        TO service_role;
        GRANT EXECUTE ON FUNCTION
            public.nowv_transition_audio_call(UUID, TEXT, TEXT)
        TO service_role;
        GRANT EXECUTE ON FUNCTION
            public.nowv_send_audio_signal(UUID, TEXT, TEXT, JSONB)
        TO service_role;
    END IF;
END;
$permissions$;

COMMIT;
