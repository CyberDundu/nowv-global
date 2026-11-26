BEGIN;

ALTER TABLE public.nowv_messages
    ADD COLUMN translated_text_audio_storage_path TEXT,
    ADD COLUMN translated_text_audio_mime_type TEXT,
    ADD COLUMN translated_text_audio_available BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE public.nowv_messages
    ADD CONSTRAINT nowv_messages_translated_text_audio_valid
    CHECK (
        (
            translated_text_audio_storage_path IS NULL
            AND translated_text_audio_mime_type IS NULL
            AND translated_text_audio_available = FALSE
        )
        OR
        (
            message_type = 'text'
            AND translated_text_audio_storage_path IS NOT NULL
            AND translated_text_audio_storage_path
                LIKE conversation_id::TEXT || '/%'
            AND translated_text_audio_storage_path
                !~ '(^/|(^|/)\.\.(/|$))'
            AND translated_text_audio_mime_type = 'audio/wav'
            AND translated_text_audio_available = TRUE
        )
    );

GRANT UPDATE (
    translated_text_audio_storage_path,
    translated_text_audio_mime_type,
    translated_text_audio_available
) ON TABLE public.nowv_messages TO service_role;

COMMENT ON COLUMN public.nowv_messages.translated_text_audio_storage_path IS
    'Private server-side WAV audio generated from translated text; never returned in message history.';

COMMENT ON COLUMN public.nowv_messages.translated_text_audio_available IS
    'True only after private translated-text audio has been stored successfully.';

COMMIT;
