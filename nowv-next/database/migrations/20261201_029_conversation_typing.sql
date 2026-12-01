BEGIN;

-- Short-lived typing state, never included in message history.
CREATE TABLE IF NOT EXISTS public.nowv_conversation_typing (
    conversation_id UUID NOT NULL
        REFERENCES public.nowv_conversations (conversation_id)
        ON DELETE CASCADE,
    user_id TEXT NOT NULL
        REFERENCES public.nowv_users (nowv_id)
        ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (conversation_id, user_id)
);

CREATE INDEX IF NOT EXISTS nowv_conversation_typing_expiry_idx
ON public.nowv_conversation_typing (expires_at);

ALTER TABLE public.nowv_conversation_typing ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.nowv_conversation_typing
FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE
ON TABLE public.nowv_conversation_typing
TO service_role;

CREATE OR REPLACE FUNCTION public.nowv_set_conversation_typing(
    p_conversation_id UUID,
    p_user_id TEXT,
    p_is_typing BOOLEAN
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_conversation_participants AS participant
        WHERE participant.conversation_id = p_conversation_id
          AND participant.user_id = p_user_id
    ) THEN
        RAISE EXCEPTION 'Conversation not found or access denied.'
            USING ERRCODE = 'P0002';
    END IF;

    IF p_is_typing THEN
        INSERT INTO public.nowv_conversation_typing (
            conversation_id, user_id, expires_at
        )
        VALUES (
            p_conversation_id, p_user_id, now() + interval '6 seconds'
        )
        ON CONFLICT (conversation_id, user_id)
        DO UPDATE SET expires_at = EXCLUDED.expires_at;
    ELSE
        DELETE FROM public.nowv_conversation_typing
        WHERE conversation_id = p_conversation_id
          AND user_id = p_user_id;
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION public.nowv_is_peer_typing(
    p_conversation_id UUID,
    p_user_id TEXT
)
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM public.nowv_conversation_participants AS peer
        JOIN public.nowv_conversation_typing AS typing
          ON typing.conversation_id = peer.conversation_id
         AND typing.user_id = peer.user_id
        WHERE peer.conversation_id = p_conversation_id
          AND peer.user_id <> p_user_id
          AND typing.expires_at > now()
    );
$$;

REVOKE ALL ON FUNCTION public.nowv_set_conversation_typing(UUID, TEXT, BOOLEAN)
FROM PUBLIC, anon, authenticated;

REVOKE ALL ON FUNCTION public.nowv_is_peer_typing(UUID, TEXT)
FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_set_conversation_typing(UUID, TEXT, BOOLEAN)
TO service_role;

GRANT EXECUTE ON FUNCTION public.nowv_is_peer_typing(UUID, TEXT)
TO service_role;

COMMIT;
