BEGIN;

-- Message lifecycle and relationship metadata.
ALTER TABLE public.nowv_messages
    ADD COLUMN edited_at TIMESTAMPTZ,
    ADD COLUMN deleted_at TIMESTAMPTZ,
    ADD COLUMN reply_to_message_id UUID,
    ADD COLUMN forwarded_from_message_id UUID;

-- Composite key supports a reply reference restricted to the same chat.
ALTER TABLE public.nowv_messages
    ADD CONSTRAINT nowv_messages_conversation_message_unique
    UNIQUE (conversation_id, message_id);

ALTER TABLE public.nowv_messages
    ADD CONSTRAINT nowv_messages_reply_same_conversation_fk
    FOREIGN KEY (conversation_id, reply_to_message_id)
    REFERENCES public.nowv_messages (conversation_id, message_id)
    ON DELETE SET NULL (reply_to_message_id);

-- Forward references may point to a message in another conversation.
ALTER TABLE public.nowv_messages
    ADD CONSTRAINT nowv_messages_forward_source_fk
    FOREIGN KEY (forwarded_from_message_id)
    REFERENCES public.nowv_messages (message_id)
    ON DELETE SET NULL;

CREATE INDEX nowv_messages_reply_idx
    ON public.nowv_messages (conversation_id, reply_to_message_id)
    WHERE reply_to_message_id IS NOT NULL;

CREATE INDEX nowv_messages_forward_source_idx
    ON public.nowv_messages (forwarded_from_message_id)
    WHERE forwarded_from_message_id IS NOT NULL;

-- Reactions are independent records, not message-body updates.
CREATE TABLE public.nowv_message_reactions (
    reaction_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL,
    message_id UUID NOT NULL,
    user_id TEXT NOT NULL,
    emoji TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_message_reactions_emoji_valid
        CHECK (
            char_length(emoji) BETWEEN 1 AND 16
            AND emoji = btrim(emoji)
        ),

    CONSTRAINT nowv_message_reactions_unique
        UNIQUE (message_id, user_id, emoji),

    CONSTRAINT nowv_message_reactions_message_fk
        FOREIGN KEY (conversation_id, message_id)
        REFERENCES public.nowv_messages (conversation_id, message_id)
        ON DELETE CASCADE,

    CONSTRAINT nowv_message_reactions_participant_fk
        FOREIGN KEY (conversation_id, user_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE
);

CREATE INDEX nowv_message_reactions_message_idx
    ON public.nowv_message_reactions (conversation_id, message_id);

ALTER TABLE public.nowv_message_reactions ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.nowv_message_reactions
    FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, DELETE
    ON TABLE public.nowv_message_reactions TO service_role;

-- Keep message updates narrowly scoped.
GRANT UPDATE (
    body,
    edited_at,
    translated_text,
    source_language,
    target_language,
    translated_text_audio_storage_path,
    translated_text_audio_mime_type,
    translated_text_audio_available,
    deleted_at
) ON TABLE public.nowv_messages TO service_role;

-- Edit only the sender's own, undeleted text messages.
CREATE OR REPLACE FUNCTION public.nowv_edit_text_message(
    p_user_id TEXT,
    p_conversation_id UUID,
    p_message_id UUID,
    p_body TEXT
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_message public.nowv_messages%ROWTYPE;
    v_previous_audio_path TEXT;
BEGIN
    IF p_user_id IS NULL
       OR btrim(p_user_id) = ''
       OR p_body IS NULL
       OR char_length(p_body) NOT BETWEEN 1 AND 4000
       OR p_body <> btrim(p_body)
    THEN
        RAISE EXCEPTION 'Invalid message edit.'
            USING ERRCODE = '22023';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_conversation_participants
        WHERE conversation_id = p_conversation_id
          AND user_id = p_user_id
    ) THEN
        RAISE EXCEPTION 'Message not found.'
            USING ERRCODE = 'P0002';
    END IF;

    SELECT translated_text_audio_storage_path
    INTO v_previous_audio_path
    FROM public.nowv_messages
    WHERE conversation_id = p_conversation_id
      AND message_id = p_message_id
      AND sender_id = p_user_id
      AND message_type = 'text'
      AND deleted_at IS NULL
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Message not found or cannot be edited.'
            USING ERRCODE = 'P0002';
    END IF;

    UPDATE public.nowv_messages AS m
    SET body = p_body,
        edited_at = clock_timestamp(),
        translated_text = NULL,
        source_language = NULL,
        target_language = NULL,
        translated_text_audio_storage_path = NULL,
        translated_text_audio_mime_type = NULL,
        translated_text_audio_available = FALSE
    WHERE m.conversation_id = p_conversation_id
      AND m.message_id = p_message_id
      AND m.sender_id = p_user_id
      AND m.message_type = 'text'
      AND m.deleted_at IS NULL
    RETURNING m.* INTO v_message;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Message not found or cannot be edited.'
            USING ERRCODE = 'P0002';
    END IF;

    RETURN jsonb_build_object(
        'message', to_jsonb(v_message),
        'previous_translated_text_audio_storage_path',
            v_previous_audio_path
    );
END;
$$;

-- Soft-delete only the sender's own message.
-- Keep private storage paths so failed file cleanup can be retried.
CREATE OR REPLACE FUNCTION public.nowv_delete_message(
    p_user_id TEXT,
    p_conversation_id UUID,
    p_message_id UUID
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_message public.nowv_messages%ROWTYPE;
BEGIN
    IF p_user_id IS NULL OR btrim(p_user_id) = '' THEN
        RAISE EXCEPTION 'Invalid message deletion.'
            USING ERRCODE = '22023';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_conversation_participants
        WHERE conversation_id = p_conversation_id
          AND user_id = p_user_id
    ) THEN
        RAISE EXCEPTION 'Message not found.'
            USING ERRCODE = 'P0002';
    END IF;

    SELECT *
    INTO v_message
    FROM public.nowv_messages
    WHERE conversation_id = p_conversation_id
      AND message_id = p_message_id
      AND sender_id = p_user_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Message not found or cannot be deleted.'
            USING ERRCODE = 'P0002';
    END IF;

    IF v_message.deleted_at IS NULL THEN
        UPDATE public.nowv_messages
        SET deleted_at = clock_timestamp()
        WHERE conversation_id = p_conversation_id
          AND message_id = p_message_id
        RETURNING * INTO v_message;
    END IF;

    RETURN jsonb_build_object(
        'message_id', v_message.message_id,
        'deleted_at', v_message.deleted_at,
        'audio_storage_path', v_message.audio_storage_path,
        'translated_audio_storage_path',
            v_message.translated_audio_storage_path,
        'translated_text_audio_storage_path',
            v_message.translated_text_audio_storage_path,
        'attachment_storage_path', v_message.attachment_storage_path
    );
END;
$$;

-- Add a reaction only when the caller is a participant and the
-- target message is still visible.
CREATE OR REPLACE FUNCTION public.nowv_add_message_reaction(
    p_user_id TEXT,
    p_conversation_id UUID,
    p_message_id UUID,
    p_emoji TEXT
)
RETURNS SETOF public.nowv_message_reactions
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_user_id IS NULL
       OR btrim(p_user_id) = ''
       OR p_emoji IS NULL
       OR char_length(p_emoji) NOT BETWEEN 1 AND 16
       OR p_emoji <> btrim(p_emoji)
    THEN
        RAISE EXCEPTION 'Invalid reaction.'
            USING ERRCODE = '22023';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_conversation_participants
        WHERE conversation_id = p_conversation_id
          AND user_id = p_user_id
    ) THEN
        RAISE EXCEPTION 'Message not found.'
            USING ERRCODE = 'P0002';
    END IF;

    -- Serialize reaction insertion with concurrent message deletion.
    PERFORM 1
    FROM public.nowv_messages
    WHERE conversation_id = p_conversation_id
      AND message_id = p_message_id
      AND deleted_at IS NULL
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Message not found.'
            USING ERRCODE = 'P0002';
    END IF;

    RETURN QUERY
    INSERT INTO public.nowv_message_reactions (
        conversation_id, message_id, user_id, emoji
    )
    VALUES (
        p_conversation_id, p_message_id, p_user_id, p_emoji
    )
    ON CONFLICT (message_id, user_id, emoji) DO NOTHING
    RETURNING *;
END;
$$;

-- A participant can remove only their own reaction.
CREATE OR REPLACE FUNCTION public.nowv_remove_message_reaction(
    p_user_id TEXT,
    p_conversation_id UUID,
    p_message_id UUID,
    p_emoji TEXT
)
RETURNS BOOLEAN
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_deleted INTEGER;
BEGIN
    IF p_user_id IS NULL
       OR btrim(p_user_id) = ''
       OR p_emoji IS NULL
       OR char_length(p_emoji) NOT BETWEEN 1 AND 16
       OR p_emoji <> btrim(p_emoji)
    THEN
        RAISE EXCEPTION 'Invalid reaction.'
            USING ERRCODE = '22023';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_conversation_participants
        WHERE conversation_id = p_conversation_id
          AND user_id = p_user_id
    ) THEN
        RAISE EXCEPTION 'Message not found.'
            USING ERRCODE = 'P0002';
    END IF;

    DELETE FROM public.nowv_message_reactions
    WHERE conversation_id = p_conversation_id
      AND message_id = p_message_id
      AND user_id = p_user_id
      AND emoji = p_emoji;

    GET DIAGNOSTICS v_deleted = ROW_COUNT;
    RETURN v_deleted = 1;
END;
$$;

-- Restrict all action RPCs to the backend service role.
REVOKE ALL ON FUNCTION public.nowv_edit_text_message(
    TEXT, UUID, UUID, TEXT
) FROM PUBLIC, anon, authenticated;

REVOKE ALL ON FUNCTION public.nowv_delete_message(
    TEXT, UUID, UUID
) FROM PUBLIC, anon, authenticated;

REVOKE ALL ON FUNCTION public.nowv_add_message_reaction(
    TEXT, UUID, UUID, TEXT
) FROM PUBLIC, anon, authenticated;

REVOKE ALL ON FUNCTION public.nowv_remove_message_reaction(
    TEXT, UUID, UUID, TEXT
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_edit_text_message(
    TEXT, UUID, UUID, TEXT
) TO service_role;

GRANT EXECUTE ON FUNCTION public.nowv_delete_message(
    TEXT, UUID, UUID
) TO service_role;

GRANT EXECUTE ON FUNCTION public.nowv_add_message_reaction(
    TEXT, UUID, UUID, TEXT
) TO service_role;

GRANT EXECUTE ON FUNCTION public.nowv_remove_message_reaction(
    TEXT, UUID, UUID, TEXT
) TO service_role;

COMMIT;
