BEGIN;

ALTER TABLE public.nowv_messages
    ADD COLUMN shared_product_snapshot JSONB;

COMMENT ON COLUMN public.nowv_messages.shared_product_snapshot IS
    'Server-generated product details captured when a product is shared in a conversation.';

-- Preserve the complete installed message-type constraint and add a
-- strictly validated product-message branch.
DO $migration$
DECLARE
    v_existing_expression TEXT;
    v_product_expression TEXT := $product$
        message_type = 'product'
        AND body = 'Product shared'
        AND shared_product_snapshot IS NOT NULL
        AND jsonb_typeof(shared_product_snapshot) = 'object'
        AND shared_product_snapshot ? 'product_id'
        AND shared_product_snapshot ? 'name'
        AND shared_product_snapshot ? 'seller'
        AND jsonb_typeof(shared_product_snapshot->'images') = 'array'
        AND audio_storage_path IS NULL
        AND audio_mime_type IS NULL
        AND audio_duration_ms IS NULL
        AND transcription IS NULL
        AND transcription_language IS NULL
        AND translated_audio_storage_path IS NULL
        AND translated_audio_mime_type IS NULL
        AND translated_audio_available = FALSE
        AND translated_text IS NULL
        AND source_language IS NULL
        AND target_language IS NULL
        AND translated_text_audio_storage_path IS NULL
        AND translated_text_audio_mime_type IS NULL
        AND translated_text_audio_available = FALSE
        AND attachment_storage_path IS NULL
        AND attachment_mime_type IS NULL
        AND attachment_filename IS NULL
        AND attachment_size_bytes IS NULL
        AND attachment_kind IS NULL
        AND attachment_caption IS NULL
        AND reply_to_message_id IS NULL
        AND forwarded_from_message_id IS NULL
    $product$;
BEGIN
    SELECT pg_get_expr(conbin, conrelid)
    INTO v_existing_expression
    FROM pg_constraint
    WHERE conrelid = 'public.nowv_messages'::regclass
      AND conname = 'nowv_messages_message_type_valid'
      AND contype = 'c';

    IF v_existing_expression IS NULL THEN
        RAISE EXCEPTION 'Existing message type constraint not found.';
    END IF;

    ALTER TABLE public.nowv_messages
        DROP CONSTRAINT nowv_messages_message_type_valid;

    EXECUTE format(
        'ALTER TABLE public.nowv_messages '
        || 'ADD CONSTRAINT nowv_messages_message_type_valid '
        || 'CHECK (((%s) AND '
        || '(message_type = ''product'' OR shared_product_snapshot IS NULL)) '
        || 'OR (%s))',
        v_existing_expression,
        v_product_expression
    );
END;
$migration$;

CREATE INDEX IF NOT EXISTS nowv_messages_product_shares_conversation_created_idx
    ON public.nowv_messages (conversation_id, created_at, message_id)
    WHERE message_type = 'product';

-- Include product snapshots in incoming-message results. Deleted messages
-- return a safe body and no product snapshot.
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
        jsonb_agg(
            to_jsonb(message_row)
            ORDER BY message_row.created_at, message_row.message_id
        ),
        '[]'::jsonb
    )
    INTO v_messages
    FROM (
        SELECT
            m.message_id,
            m.conversation_id,
            m.sender_id,
            u.display_name AS sender_display_name,
            CASE
                WHEN m.deleted_at IS NULL THEN m.body
                ELSE 'This message was deleted'
            END AS body,
            m.message_type,
            m.audio_duration_ms,
            m.transcription,
            m.transcription_language,
            m.translated_text,
            m.source_language,
            m.target_language,
            m.translated_audio_available,
            m.attachment_mime_type,
            m.attachment_filename,
            m.attachment_size_bytes,
            m.attachment_kind,
            m.attachment_caption,
            CASE
                WHEN m.deleted_at IS NULL THEN m.shared_product_snapshot
                ELSE NULL
            END AS shared_product_snapshot,
            m.deleted_at,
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
