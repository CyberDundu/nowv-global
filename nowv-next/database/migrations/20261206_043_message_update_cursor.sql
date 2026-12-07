BEGIN;

ALTER TABLE public.nowv_messages
ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS nowv_messages_conversation_updated_at_idx
ON public.nowv_messages (conversation_id, updated_at, message_id);

CREATE OR REPLACE FUNCTION public.nowv_set_message_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
BEGIN
    NEW.updated_at := clock_timestamp();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS nowv_messages_set_updated_at
ON public.nowv_messages;

CREATE TRIGGER nowv_messages_set_updated_at
BEFORE UPDATE ON public.nowv_messages
FOR EACH ROW
WHEN (OLD IS DISTINCT FROM NEW)
EXECUTE FUNCTION public.nowv_set_message_updated_at();

CREATE OR REPLACE FUNCTION public.nowv_list_visible_message_updates(
    p_user_id TEXT,
    p_conversation_id UUID,
    p_since TIMESTAMPTZ
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_server_time TIMESTAMPTZ := clock_timestamp();
    v_messages JSONB;
BEGIN
    IF p_user_id IS NULL OR btrim(p_user_id) = ''
       OR p_conversation_id IS NULL
       OR p_since IS NULL THEN
        RAISE EXCEPTION 'Invalid message update request.'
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

    SELECT COALESCE(
        jsonb_agg(
            to_jsonb(message)
            ORDER BY message.updated_at ASC, message.message_id ASC
        ),
        '[]'::jsonb
    )
    INTO v_messages
    FROM public.nowv_messages AS message
    WHERE message.conversation_id = p_conversation_id
      AND message.updated_at >= p_since
      AND message.updated_at <= v_server_time
      AND NOT EXISTS (
          SELECT 1
          FROM public.nowv_message_hidden_for_users AS hidden
          WHERE hidden.conversation_id = message.conversation_id
            AND hidden.message_id = message.message_id
            AND hidden.user_id = p_user_id
      );

    RETURN jsonb_build_object(
        'server_time', v_server_time,
        'messages', v_messages
    );
END;
$$;

REVOKE ALL ON FUNCTION public.nowv_list_visible_message_updates(
    TEXT, UUID, TIMESTAMPTZ
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_list_visible_message_updates(
    TEXT, UUID, TIMESTAMPTZ
) TO service_role;

COMMIT;
