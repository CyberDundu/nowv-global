BEGIN;

-- Remove broad update permissions. Translation enrichment is limited
-- to the five fields that may be changed after message creation.
REVOKE UPDATE ON TABLE public.nowv_messages
FROM PUBLIC, anon, authenticated, service_role;

REVOKE UPDATE (
    translated_text,
    source_language,
    target_language,
    transcription,
    transcription_language
) ON TABLE public.nowv_messages
FROM PUBLIC, anon, authenticated, service_role;

GRANT UPDATE (
    translated_text,
    source_language,
    target_language,
    transcription,
    transcription_language
) ON TABLE public.nowv_messages
TO service_role;

COMMIT;
