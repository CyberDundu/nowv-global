BEGIN;

-- Return incoming messages across every conversation belonging to a user.
-- The caller is authenticated by the backend; this RPC is service_role-only.
-- A JSON envelope always includes server_time, even when there are no messages.

CREATE OR REPLACE FUNCTION public.nowv_get_incoming_messages(
    p_user_id TEXT,
    p_after_created_at TIMESTAMPTZ DEFAULT NULL,
    p_after_message_id UUID DEFAULT NULL,
    p_limit INTEGER DEFAULT 100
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
    IF p_user_id IS NULL
       OR btrim(p_user_id) = ''
       OR p_limit IS NULL
       OR p_limit < 1
       OR p_limit > 100
       OR ((p_after_created_at IS NULL) <> (p_after_message_id IS NULL))
    THEN
        RAISE EXCEPTION 'Invalid incoming message query.';
    END IF;

    SELECT COALESCE(
        jsonb_agg(to_jsonb(message_row)
                  ORDER BY message_row.created_at, message_row.message_id),
        '[]'::jsonb
    )
    INTO v_messages
    FROM (
        SELECT
            m.message_id,
            m.conversation_id,
            m.sender_id,
            u.display_name AS sender_display_name,
            m.body,
            m.created_at
        FROM public.nowv_conversation_participants AS mine
        JOIN public.nowv_messages AS m
          ON m.conversation_id = mine.conversation_id
        JOIN public.nowv_users AS u
          ON u.nowv_id = m.sender_id
        WHERE mine.user_id = p_user_id
          AND m.sender_id <> p_user_id
          AND p_after_created_at IS NOT NULL
          AND (m.created_at, m.message_id)
              > (p_after_created_at, p_after_message_id)
        ORDER BY m.created_at, m.message_id
        LIMIT p_limit
    ) AS message_row;

    RETURN jsonb_build_object(
        'server_time', v_server_time,
        'messages', v_messages
    );
END;
$$;

REVOKE ALL ON FUNCTION public.nowv_get_incoming_messages(
    TEXT, TIMESTAMPTZ, UUID, INTEGER
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_get_incoming_messages(
    TEXT, TIMESTAMPTZ, UUID, INTEGER
) TO service_role;

COMMIT;
