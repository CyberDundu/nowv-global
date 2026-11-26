BEGIN;

ALTER TABLE public.nowv_messages
    ADD COLUMN translated_audio_storage_path TEXT,
    ADD COLUMN translated_audio_mime_type TEXT,
    ADD COLUMN translated_audio_available BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE public.nowv_messages
    DROP CONSTRAINT nowv_messages_message_type_valid;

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
            AND translated_audio_storage_path IS NULL
            AND translated_audio_mime_type IS NULL
            AND translated_audio_available = FALSE
        )
        OR
        (
            message_type = 'voice'
            AND body = 'Voice message'
            AND audio_storage_path IS NOT NULL
            AND audio_storage_path LIKE conversation_id::text || '/%'
            AND audio_storage_path !~ '(^/|(^|/)\.\.(/|$))'
            AND audio_mime_type IN (
                'audio/webm', 'audio/ogg', 'audio/mp4',
                'audio/mpeg', 'audio/wav'
            )
            AND audio_duration_ms BETWEEN 1 AND 180000
            AND char_length(COALESCE(transcription, '')) <= 20000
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
                    AND translated_audio_storage_path LIKE conversation_id::text || '/%'
                    AND translated_audio_storage_path !~ '(^/|(^|/)\.\.(/|$))'
                    AND translated_audio_mime_type = 'audio/wav'
                    AND translated_audio_available = TRUE
                )
            )
        )
    );

GRANT UPDATE (
    translated_audio_storage_path,
    translated_audio_mime_type,
    translated_audio_available
) ON TABLE public.nowv_messages TO service_role;

COMMIT;
