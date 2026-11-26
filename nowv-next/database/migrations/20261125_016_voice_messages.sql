BEGIN;

-- Add voice-message support without changing existing text messages.
ALTER TABLE public.nowv_messages
    ADD COLUMN message_type TEXT NOT NULL DEFAULT 'text',
    ADD COLUMN audio_storage_path TEXT,
    ADD COLUMN audio_mime_type TEXT,
    ADD COLUMN audio_duration_ms INTEGER,
    ADD COLUMN transcription TEXT,
    ADD COLUMN transcription_language TEXT;

ALTER TABLE public.nowv_messages
    ADD CONSTRAINT nowv_messages_message_type_valid
    CHECK (
        (
            message_type = 'text'
            AND audio_storage_path IS NULL
            AND audio_mime_type IS NULL
            AND audio_duration_ms IS NULL
            AND transcription IS NULL
            AND transcription_language IS NULL
        )
        OR
        (
            message_type = 'voice'
            AND body = 'Voice message'
            AND audio_storage_path IS NOT NULL
            AND audio_storage_path LIKE conversation_id::text || '/%'
            AND audio_storage_path !~ '(^/|(^|/)\.\.(/|$))'
            AND audio_mime_type IS NOT NULL
            AND audio_duration_ms IS NOT NULL
            AND audio_mime_type IN (
                'audio/webm',
                'audio/ogg',
                'audio/mp4',
                'audio/mpeg',
                'audio/wav'
            )
            AND audio_duration_ms BETWEEN 1 AND 180000
            AND char_length(COALESCE(transcription, '')) <= 20000
            AND (
                transcription IS NOT NULL
                OR transcription_language IS NULL
            )
        )
    );

CREATE INDEX nowv_messages_voice_lookup_idx
    ON public.nowv_messages (conversation_id, created_at DESC)
    WHERE message_type = 'voice';

-- Create the private bucket when Supabase Storage is installed.
-- Local Postgres-only development uses the private filesystem adapter.
DO $$
BEGIN
    IF to_regclass('storage.buckets') IS NOT NULL THEN
        EXECUTE $bucket$
            INSERT INTO storage.buckets (
                id, name, public, file_size_limit, allowed_mime_types
            )
            VALUES (
                'nowv-voice-notes',
                'nowv-voice-notes',
                FALSE,
                10485760,
                ARRAY[
                    'audio/webm',
                    'audio/ogg',
                    'audio/mp4',
                    'audio/mpeg',
                    'audio/wav'
                ]::text[]
            )
            ON CONFLICT (id)
            DO UPDATE SET
                public = FALSE,
                file_size_limit = 10485760,
                allowed_mime_types = EXCLUDED.allowed_mime_types
        $bucket$;
    END IF;
END;
$$;

-- Extend incoming-message notification data for voice-message awareness.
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

-- Keep the RPC restricted to the trusted backend.
REVOKE ALL ON FUNCTION public.nowv_get_incoming_messages(
    TEXT, TIMESTAMPTZ, UUID, INTEGER
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_get_incoming_messages(
    TEXT, TIMESTAMPTZ, UUID, INTEGER
) TO service_role;

COMMIT;
