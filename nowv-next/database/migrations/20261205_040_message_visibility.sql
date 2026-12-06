BEGIN;

CREATE TABLE public.nowv_message_hidden_for_users (
    conversation_id UUID NOT NULL,
    message_id UUID NOT NULL,
    user_id TEXT NOT NULL,
    hidden_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

    PRIMARY KEY (conversation_id, message_id, user_id),

    CONSTRAINT nowv_message_hidden_message_fk
        FOREIGN KEY (conversation_id, message_id)
        REFERENCES public.nowv_messages (conversation_id, message_id)
        ON DELETE CASCADE,

    CONSTRAINT nowv_message_hidden_participant_fk
        FOREIGN KEY (conversation_id, user_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE
);

CREATE INDEX nowv_message_hidden_user_conversation_idx
    ON public.nowv_message_hidden_for_users
        (user_id, conversation_id);

CREATE TABLE public.nowv_conversation_hidden_for_users (
    conversation_id UUID NOT NULL,
    user_id TEXT NOT NULL,
    hidden_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

    PRIMARY KEY (conversation_id, user_id),

    CONSTRAINT nowv_conversation_hidden_participant_fk
        FOREIGN KEY (conversation_id, user_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE
);

CREATE OR REPLACE FUNCTION public.nowv_hide_message_for_me(
    p_user_id TEXT,
    p_conversation_id UUID,
    p_message_id UUID
)
RETURNS BOOLEAN
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_user_id IS NULL OR btrim(p_user_id) = '' THEN
        RAISE EXCEPTION 'Invalid message visibility request.'
            USING ERRCODE = '22023';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_conversation_participants
        WHERE conversation_id = p_conversation_id
          AND user_id = p_user_id
    ) OR NOT EXISTS (
        SELECT 1
        FROM public.nowv_messages
        WHERE conversation_id = p_conversation_id
          AND message_id = p_message_id
    ) THEN
        RAISE EXCEPTION 'Message not found.'
            USING ERRCODE = 'P0002';
    END IF;

    INSERT INTO public.nowv_message_hidden_for_users (
        conversation_id, message_id, user_id
    )
    VALUES (p_conversation_id, p_message_id, p_user_id)
    ON CONFLICT (conversation_id, message_id, user_id) DO NOTHING;

    RETURN TRUE;
END;
$$;

CREATE OR REPLACE FUNCTION public.nowv_hide_conversation_for_me(
    p_user_id TEXT,
    p_conversation_id UUID
)
RETURNS BOOLEAN
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_user_id IS NULL OR btrim(p_user_id) = '' THEN
        RAISE EXCEPTION 'Invalid conversation visibility request.'
            USING ERRCODE = '22023';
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

    INSERT INTO public.nowv_conversation_hidden_for_users (
        conversation_id, user_id, hidden_at
    )
    VALUES (p_conversation_id, p_user_id, clock_timestamp())
    ON CONFLICT (conversation_id, user_id)
    DO UPDATE SET hidden_at = EXCLUDED.hidden_at;

    RETURN TRUE;
END;
$$;

CREATE OR REPLACE FUNCTION public.nowv_get_hidden_conversation_ids(
    p_user_id TEXT
)
RETURNS TABLE (conversation_id UUID)
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
    SELECT hidden.conversation_id
    FROM public.nowv_conversation_hidden_for_users AS hidden
    WHERE hidden.user_id = p_user_id
      AND NOT EXISTS (
          SELECT 1
          FROM public.nowv_messages AS message
          WHERE message.conversation_id = hidden.conversation_id
            AND message.sender_id <> p_user_id
            AND message.created_at > hidden.hidden_at
      );
$$;

REVOKE ALL ON TABLE
    public.nowv_message_hidden_for_users,
    public.nowv_conversation_hidden_for_users
FROM PUBLIC, anon, authenticated;

REVOKE ALL ON FUNCTION public.nowv_hide_message_for_me(
    TEXT, UUID, UUID
) FROM PUBLIC, anon, authenticated;

REVOKE ALL ON FUNCTION public.nowv_hide_conversation_for_me(
    TEXT, UUID
) FROM PUBLIC, anon, authenticated;

REVOKE ALL ON FUNCTION public.nowv_get_hidden_conversation_ids(
    TEXT
) FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
    public.nowv_message_hidden_for_users,
    public.nowv_conversation_hidden_for_users
TO service_role;

GRANT EXECUTE ON FUNCTION public.nowv_hide_message_for_me(
    TEXT, UUID, UUID
) TO service_role;

GRANT EXECUTE ON FUNCTION public.nowv_hide_conversation_for_me(
    TEXT, UUID
) TO service_role;

GRANT EXECUTE ON FUNCTION public.nowv_get_hidden_conversation_ids(
    TEXT
) TO service_role;

COMMIT;
