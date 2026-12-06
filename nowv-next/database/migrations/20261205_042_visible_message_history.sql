BEGIN;

CREATE OR REPLACE FUNCTION public.nowv_list_visible_messages(
    p_user_id TEXT,
    p_conversation_id UUID,
    p_offset INTEGER,
    p_limit INTEGER
)
RETURNS SETOF public.nowv_messages
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_user_id IS NULL OR btrim(p_user_id) = ''
       OR p_offset IS NULL OR p_offset < 0
       OR p_limit IS NULL OR p_limit < 1 OR p_limit > 100 THEN
        RAISE EXCEPTION 'Invalid message history request.'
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

    RETURN QUERY
    SELECT message.*
    FROM public.nowv_messages AS message
    WHERE message.conversation_id = p_conversation_id
      AND NOT EXISTS (
          SELECT 1
          FROM public.nowv_message_hidden_for_users AS hidden
          WHERE hidden.conversation_id = message.conversation_id
            AND hidden.message_id = message.message_id
            AND hidden.user_id = p_user_id
      )
    ORDER BY message.created_at DESC, message.message_id DESC
    OFFSET p_offset
    LIMIT p_limit;
END;
$$;

CREATE OR REPLACE FUNCTION public.nowv_list_visible_message_reply_previews(
    p_user_id TEXT,
    p_conversation_id UUID,
    p_message_ids UUID[]
)
RETURNS TABLE (
    message_id UUID,
    conversation_id UUID,
    sender_id TEXT,
    body TEXT,
    message_type TEXT
)
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
    SELECT message.message_id,
           message.conversation_id,
           message.sender_id,
           message.body,
           message.message_type
    FROM public.nowv_messages AS message
    WHERE message.conversation_id = p_conversation_id
      AND message.message_id = ANY(COALESCE(p_message_ids, ARRAY[]::UUID[]))
      AND message.deleted_at IS NULL
      AND EXISTS (
          SELECT 1
          FROM public.nowv_conversation_participants AS participant
          WHERE participant.conversation_id = p_conversation_id
            AND participant.user_id = p_user_id
      )
      AND NOT EXISTS (
          SELECT 1
          FROM public.nowv_message_hidden_for_users AS hidden
          WHERE hidden.conversation_id = message.conversation_id
            AND hidden.message_id = message.message_id
            AND hidden.user_id = p_user_id
      );
$$;

REVOKE ALL ON FUNCTION public.nowv_list_visible_messages(
    TEXT, UUID, INTEGER, INTEGER
) FROM PUBLIC, anon, authenticated;

REVOKE ALL ON FUNCTION public.nowv_list_visible_message_reply_previews(
    TEXT, UUID, UUID[]
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_list_visible_messages(
    TEXT, UUID, INTEGER, INTEGER
) TO service_role;

GRANT EXECUTE ON FUNCTION public.nowv_list_visible_message_reply_previews(
    TEXT, UUID, UUID[]
) TO service_role;

COMMIT;
