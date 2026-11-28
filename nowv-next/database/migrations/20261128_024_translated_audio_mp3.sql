BEGIN;

-- Preserve the complete currently installed message-type constraint.
-- Change only the translated voice audio MIME restriction.
DO $migration$
DECLARE
    v_definition TEXT;
    v_updated_definition TEXT;
    v_old_expression TEXT :=
        $$ (translated_audio_mime_type = 'audio/wav'::text) $$;
    v_new_expression TEXT :=
        $$ (translated_audio_mime_type = ANY (ARRAY['audio/wav'::text, 'audio/mpeg'::text])) $$;
BEGIN
    SELECT pg_get_constraintdef(oid)
    INTO v_definition
    FROM pg_constraint
    WHERE conrelid = 'public.nowv_messages'::regclass
      AND conname = 'nowv_messages_message_type_valid';

    IF v_definition IS NULL THEN
        RAISE EXCEPTION 'Existing message type constraint not found.';
    END IF;

    IF length(v_definition) - length(replace(v_definition, v_old_expression, ''))
       <> length(v_old_expression) THEN
        RAISE EXCEPTION
            'Expected translated voice WAV restriction was not found exactly once.';
    END IF;

    v_updated_definition := replace(
        v_definition,
        v_old_expression,
        v_new_expression
    );

    ALTER TABLE public.nowv_messages
        DROP CONSTRAINT nowv_messages_message_type_valid;

    EXECUTE
        'ALTER TABLE public.nowv_messages '
        || 'ADD CONSTRAINT nowv_messages_message_type_valid '
        || v_updated_definition;
END;
$migration$;

-- Allow MP3 for translated text audio while retaining the text-only rule.
ALTER TABLE public.nowv_messages
    DROP CONSTRAINT nowv_messages_translated_text_audio_valid;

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
            AND translated_text_audio_mime_type IN ('audio/wav', 'audio/mpeg')
            AND translated_text_audio_available = TRUE
        )
    );

COMMENT ON COLUMN public.nowv_messages.translated_text_audio_storage_path IS
    'Private server-side translated-text audio; never returned in message history.';

COMMIT;
