BEGIN;

-- SELECT FOR UPDATE requires UPDATE privilege on at least one column.
-- The RPC only locks conversation rows; it does not modify conversations.
GRANT UPDATE (conversation_id)
    ON TABLE public.nowv_conversations
    TO service_role;

COMMIT;
