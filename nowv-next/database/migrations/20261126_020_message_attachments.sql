BEGIN;

ALTER TABLE public.nowv_messages
    ADD COLUMN attachment_storage_path TEXT,
    ADD COLUMN attachment_mime_type TEXT,
    ADD COLUMN attachment_filename TEXT,
    ADD COLUMN attachment_size_bytes BIGINT,
    ADD COLUMN attachment_kind TEXT,
    ADD COLUMN attachment_caption TEXT;

COMMENT ON COLUMN public.nowv_messages.attachment_storage_path IS
    'Private server-side attachment path; never returned in message history.';
COMMENT ON COLUMN public.nowv_messages.attachment_caption IS
    'Original sender-provided caption, retained separately from translated text.';

ALTER TABLE public.nowv_messages
    DROP CONSTRAINT IF EXISTS nowv_messages_message_type_valid;

ALTER TABLE public.nowv_messages
    ADD CONSTRAINT nowv_messages_message_type_valid CHECK (
        (
            message_type = 'text'
            AND audio_storage_path IS NULL
            AND audio_mime_type IS NULL
            AND audio_duration_ms IS NULL
            AND transcription IS NULL
            AND transcription_language IS NULL
            AND translated_audio_storage_path IS NULL
            AND translated_audio_mime_type IS NULL
            AND translated_audio_available = FALSE
            AND attachment_storage_path IS NULL
            AND attachment_mime_type IS NULL
            AND attachment_filename IS NULL
            AND attachment_size_bytes IS NULL
            AND attachment_kind IS NULL
            AND attachment_caption IS NULL
        )
        OR
        (
            message_type = 'voice'
            AND body = 'Voice message'
            AND audio_storage_path IS NOT NULL
            AND audio_storage_path LIKE conversation_id::TEXT || '/%'
            AND audio_storage_path !~ '(^|/)\.\.(/|$)'
            AND audio_mime_type IN (
                'audio/webm', 'audio/ogg', 'audio/mp4',
                'audio/mpeg', 'audio/wav'
            )
            AND audio_duration_ms BETWEEN 1 AND 180000
            AND (transcription IS NULL OR char_length(transcription) <= 20000)
            AND (
                transcription IS NOT NULL
                OR transcription_language IS NULL
            )
            AND (
                (
                    translated_audio_storage_path IS NULL
                    AND translated_audio_mime_type IS NULL
                    AND translated_audio_available = FALSE
                )
                OR
                (
                    translated_audio_storage_path IS NOT NULL
                    AND translated_audio_storage_path
                        LIKE conversation_id::TEXT || '/%'
                    AND translated_audio_storage_path !~ '(^|/)\.\.(/|$)'
                    AND translated_audio_mime_type = 'audio/wav'
                    AND translated_audio_available = TRUE
                )
            )
            AND attachment_storage_path IS NULL
            AND attachment_mime_type IS NULL
            AND attachment_filename IS NULL
            AND attachment_size_bytes IS NULL
            AND attachment_kind IS NULL
            AND attachment_caption IS NULL
        )
        OR
        (
            message_type = 'attachment'
            AND body = 'Attachment'
            AND audio_storage_path IS NULL
            AND audio_mime_type IS NULL
            AND audio_duration_ms IS NULL
            AND translated_audio_storage_path IS NULL
            AND translated_audio_mime_type IS NULL
            AND translated_audio_available = FALSE
            AND attachment_storage_path IS NOT NULL
            AND attachment_storage_path LIKE conversation_id::TEXT || '/%'
            AND attachment_storage_path !~ '(^/|(^|/)\.\.(/|$))'
            AND attachment_mime_type IS NOT NULL
            AND attachment_filename IS NOT NULL
            AND btrim(attachment_filename) <> ''
            AND char_length(attachment_filename) BETWEEN 1 AND 180
            AND position('/' IN attachment_filename) = 0
            AND position(chr(92) IN attachment_filename) = 0
            AND attachment_filename !~ '[[:cntrl:]]'
            AND attachment_filename NOT IN ('.', '..')
            AND attachment_size_bytes IS NOT NULL
            AND attachment_size_bytes BETWEEN 1 AND 52428800
            AND (attachment_caption IS NULL OR char_length(attachment_caption) <= 2000)
            AND attachment_kind IS NOT NULL
            AND (
                (attachment_kind = 'photo' AND attachment_mime_type IN (
                    'image/jpeg', 'image/png', 'image/webp', 'image/gif'
                ))
                OR
                (attachment_kind = 'video' AND attachment_mime_type IN (
                    'video/mp4', 'video/quicktime', 'video/webm'
                ))
                OR
                (attachment_kind = 'document' AND attachment_mime_type IN (
                    'application/pdf',
                    'text/plain',
                    'text/csv',
                    'application/msword',
                    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                    'application/vnd.ms-excel',
                    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    'application/vnd.ms-powerpoint',
                    'application/vnd.openxmlformats-officedocument.presentationml.presentation'
                ))
            )
            AND (transcription IS NULL OR char_length(transcription) <= 20000)
            AND (
                transcription IS NOT NULL
                OR transcription_language IS NULL
            )
            AND (
                attachment_kind = 'video'
                OR (
                    transcription IS NULL
                    AND transcription_language IS NULL
                )
            )
        )
    );

CREATE INDEX IF NOT EXISTS nowv_messages_attachments_conversation_created_idx
    ON public.nowv_messages (conversation_id, created_at, message_id)
    WHERE message_type = 'attachment';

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
            m.body,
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
