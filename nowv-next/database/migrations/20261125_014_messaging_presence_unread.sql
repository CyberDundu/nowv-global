BEGIN;

-- Track when each participant last read a conversation.
-- Existing conversations start as read, avoiding false unread badges.
ALTER TABLE public.nowv_conversation_participants
ADD COLUMN IF NOT EXISTS last_read_at TIMESTAMPTZ NOT NULL DEFAULT now();

-- Allow the backend service role to update only the read marker.
GRANT UPDATE (last_read_at)
ON TABLE public.nowv_conversation_participants
TO service_role;

CREATE INDEX IF NOT EXISTS nowv_messages_unread_lookup_idx
ON public.nowv_messages (conversation_id, created_at DESC)
INCLUDE (sender_id);

-- Store authenticated users' latest server-recorded heartbeat.
CREATE TABLE IF NOT EXISTS public.nowv_user_presence (
    user_id TEXT PRIMARY KEY
        REFERENCES public.nowv_users (nowv_id)
        ON DELETE CASCADE,
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE public.nowv_user_presence ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.nowv_user_presence
FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE
ON TABLE public.nowv_user_presence
TO service_role;


-- Return unread counts and peer presence for the caller's conversations.
CREATE OR REPLACE FUNCTION public.nowv_get_conversation_status(
    p_user_id TEXT
)
RETURNS TABLE (
    conversation_id UUID,
    other_user_id TEXT,
    unread_count BIGINT,
    is_online BOOLEAN
)
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
    SELECT
        mine.conversation_id,
        CASE
            WHEN c.direct_user_low = p_user_id THEN c.direct_user_high
            ELSE c.direct_user_low
        END AS other_user_id,
        COUNT(m.message_id)::BIGINT AS unread_count,
        COALESCE(
            peer_presence.last_seen_at >= now() - interval '90 seconds',
            false
        ) AS is_online
    FROM public.nowv_conversation_participants AS mine
    JOIN public.nowv_conversations AS c
      ON c.conversation_id = mine.conversation_id
    LEFT JOIN public.nowv_conversation_participants AS theirs
      ON theirs.conversation_id = mine.conversation_id
     AND theirs.user_id <> p_user_id
    LEFT JOIN public.nowv_user_presence AS peer_presence
      ON peer_presence.user_id = theirs.user_id
    LEFT JOIN public.nowv_messages AS m
      ON m.conversation_id = mine.conversation_id
     AND m.sender_id <> p_user_id
     AND m.created_at > mine.last_read_at
    WHERE mine.user_id = p_user_id
    GROUP BY
        mine.conversation_id,
        c.direct_user_low,
        c.direct_user_high,
        peer_presence.last_seen_at;
$$;

-- Use the database clock for read markers.
CREATE OR REPLACE FUNCTION public.nowv_mark_conversation_read(
    p_user_id TEXT,
    p_conversation_id UUID
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
BEGIN
    UPDATE public.nowv_conversation_participants AS participant
       SET last_read_at = now()
     WHERE participant.conversation_id = p_conversation_id
       AND participant.user_id = p_user_id;

    RETURN FOUND;
END;
$$;

-- The caller identity is supplied by the authenticated backend session.
CREATE OR REPLACE FUNCTION public.nowv_record_presence(
    p_user_id TEXT
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
BEGIN
    INSERT INTO public.nowv_user_presence (user_id, last_seen_at)
    VALUES (p_user_id, now())
    ON CONFLICT (user_id)
    DO UPDATE SET last_seen_at = now();
END;
$$;

REVOKE ALL ON FUNCTION public.nowv_get_conversation_status(TEXT)
FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.nowv_mark_conversation_read(TEXT, UUID)
FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.nowv_record_presence(TEXT)
FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_get_conversation_status(TEXT)
TO service_role;
GRANT EXECUTE ON FUNCTION public.nowv_mark_conversation_read(TEXT, UUID)
TO service_role;
GRANT EXECUTE ON FUNCTION public.nowv_record_presence(TEXT)
TO service_role;

COMMIT;
