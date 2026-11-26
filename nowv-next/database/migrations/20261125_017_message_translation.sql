BEGIN;

ALTER TABLE public.nowv_messages
    ADD COLUMN translated_text TEXT,
    ADD COLUMN source_language TEXT,
    ADD COLUMN target_language TEXT;

ALTER TABLE public.nowv_messages
    ADD CONSTRAINT nowv_messages_translation_length_valid
    CHECK (
        translated_text IS NULL
        OR char_length(translated_text) <= 20000
    ),
    ADD CONSTRAINT nowv_messages_translation_languages_valid
    CHECK (
        (
            source_language IS NULL
            AND target_language IS NULL
        )
        OR
        (
            source_language IS NOT NULL
            AND target_language IS NOT NULL
            AND char_length(source_language) BETWEEN 1 AND 50
            AND char_length(target_language) BETWEEN 1 AND 50
        )
    );

COMMENT ON COLUMN public.nowv_messages.translated_text IS
    'Private conversation translation; original body and transcription remain unchanged.';

COMMIT;
