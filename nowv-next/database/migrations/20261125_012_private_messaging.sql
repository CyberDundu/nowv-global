
-- NowV Messenger
-- Migration 012: Private one-to-one text messaging.

BEGIN;

-- 1. Private direct conversations.
CREATE TABLE public.nowv_conversations (
    conversation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_type TEXT NOT NULL DEFAULT 'direct',

    direct_user_low TEXT NOT NULL
        REFERENCES public.nowv_users(nowv_id) ON DELETE CASCADE,

    direct_user_high TEXT NOT NULL
        REFERENCES public.nowv_users(nowv_id) ON DELETE CASCADE,

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_conversations_direct_type
        CHECK (conversation_type = 'direct'),

    CONSTRAINT nowv_conversations_distinct_users
        CHECK (direct_user_low < direct_user_high),

    CONSTRAINT nowv_conversations_direct_pair_unique
        UNIQUE (direct_user_low, direct_user_high),

    CONSTRAINT nowv_conversations_id_pair_unique
        UNIQUE (conversation_id, direct_user_low, direct_user_high)
);

-- 2. Conversation participants.
CREATE TABLE public.nowv_conversation_participants (
    conversation_id UUID NOT NULL
        REFERENCES public.nowv_conversations(conversation_id)
        ON DELETE CASCADE,

    user_id TEXT NOT NULL
        REFERENCES public.nowv_users(nowv_id)
        ON DELETE CASCADE,

    joined_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    PRIMARY KEY (conversation_id, user_id)
);

-- A participant must be one of the two users assigned
-- to the direct conversation.
CREATE OR REPLACE FUNCTION
    public.nowv_validate_conversation_participant()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_conversations AS c
        WHERE c.conversation_id = NEW.conversation_id
          AND NEW.user_id IN (
              c.direct_user_low,
              c.direct_user_high
          )
    ) THEN
        RAISE EXCEPTION
            'User is not a direct conversation participant.'
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER nowv_conversation_participant_guard
BEFORE INSERT OR UPDATE OF conversation_id, user_id
ON public.nowv_conversation_participants
FOR EACH ROW
EXECUTE FUNCTION
    public.nowv_validate_conversation_participant();

-- 3. Text messages.
CREATE TABLE public.nowv_messages (
    message_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    conversation_id UUID NOT NULL,
    sender_id TEXT NOT NULL,

    body TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_messages_body_length
        CHECK (char_length(body) BETWEEN 1 AND 4000),

    CONSTRAINT nowv_messages_sender_membership
        FOREIGN KEY (conversation_id, sender_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE
);

-- 4. Indexes.
CREATE INDEX nowv_conversation_participants_user_idx
    ON public.nowv_conversation_participants
    (user_id, conversation_id);

CREATE INDEX nowv_messages_conversation_created_idx
    ON public.nowv_messages
    (conversation_id, created_at DESC, message_id DESC);

-- 5. Enable row-level security.
ALTER TABLE public.nowv_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.nowv_conversation_participants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.nowv_messages ENABLE ROW LEVEL SECURITY;

-- 6. Restrict direct table access.
REVOKE ALL ON TABLE
    public.nowv_conversations,
    public.nowv_conversation_participants,
    public.nowv_messages
FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON TABLE
            public.nowv_conversations,
            public.nowv_conversation_participants,
            public.nowv_messages
        FROM anon;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_roles WHERE rolname = 'authenticated'
    ) THEN
        REVOKE ALL ON TABLE
            public.nowv_conversations,
            public.nowv_conversation_participants,
            public.nowv_messages
        FROM authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_roles WHERE rolname = 'service_role'
    ) THEN
        REVOKE ALL ON TABLE
            public.nowv_conversations,
            public.nowv_conversation_participants,
            public.nowv_messages
        FROM service_role;

        GRANT SELECT, INSERT ON TABLE
            public.nowv_conversations,
            public.nowv_conversation_participants,
            public.nowv_messages
        TO service_role;
    END IF;
END;
$$;

-- 7. Atomic creation or retrieval of a direct conversation.
-- p_user_id must come exclusively from the authenticated
-- server-side session, never from the frontend request.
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
AS $$
DECLARE
    v_low TEXT;
    v_high TEXT;
    v_conversation_id UUID;
    v_created BOOLEAN := FALSE;
BEGIN
    IF p_user_id IS NULL
       OR p_other_user_id IS NULL
       OR p_user_id = p_other_user_id THEN

        RAISE EXCEPTION
            'Invalid direct conversation participants.'
            USING ERRCODE = '22023';
    END IF;

    -- Both accounts must exist.
    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_users
        WHERE nowv_id = p_user_id
    ) OR NOT EXISTS (
        SELECT 1
        FROM public.nowv_users
        WHERE nowv_id = p_other_user_id
    ) THEN

        RAISE EXCEPTION
            'Conversation participant not found.'
            USING ERRCODE = '23503';
    END IF;

    -- Canonical ordering ensures both users resolve to
    -- the same unique direct-conversation pair.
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
    ON CONFLICT (direct_user_low, direct_user_high)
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
    -- This also repairs missing records on an existing chat.
    INSERT INTO public.nowv_conversation_participants (
        conversation_id,
        user_id
    )
    VALUES
        (v_conversation_id, v_low),
        (v_conversation_id, v_high)
    ON CONFLICT (conversation_id, user_id)
    DO NOTHING;

    RETURN QUERY
        SELECT v_conversation_id, v_created;
END;
$$;

-- 8. Restrict RPC execution to the trusted backend.
REVOKE ALL ON FUNCTION
    public.nowv_get_or_create_direct_conversation(TEXT, TEXT)
FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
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
$$;

COMMIT;
