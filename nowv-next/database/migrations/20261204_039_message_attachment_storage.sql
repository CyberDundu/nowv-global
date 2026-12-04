BEGIN;

-- Chat attachments are private and are only accessed through authenticated
-- application routes after conversation-membership checks.
DO $$
BEGIN
    IF to_regclass('storage.buckets') IS NOT NULL THEN
        EXECUTE $bucket$
            INSERT INTO storage.buckets (
                id,
                name,
                public,
                file_size_limit,
                allowed_mime_types
            )
            VALUES (
                'nowv-message-attachments',
                'nowv-message-attachments',
                FALSE,
                52428800,
                ARRAY[
                    'image/jpeg',
                    'image/png',
                    'image/webp',
                    'image/gif',
                    'video/mp4',
                    'video/quicktime',
                    'video/webm',
                    'application/pdf',
                    'text/plain',
                    'text/csv',
                    'application/msword',
                    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                    'application/vnd.ms-excel',
                    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    'application/vnd.ms-powerpoint',
                    'application/vnd.openxmlformats-officedocument.presentationml.presentation'
                ]::TEXT[]
            )
            ON CONFLICT (id)
            DO UPDATE SET
                public = FALSE,
                file_size_limit = 52428800,
                allowed_mime_types = EXCLUDED.allowed_mime_types
        $bucket$;
    END IF;
END;
$$;

COMMIT;
