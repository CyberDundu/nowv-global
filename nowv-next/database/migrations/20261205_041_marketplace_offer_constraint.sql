BEGIN;

DO $migration$
DECLARE
    v_expression TEXT;
    v_marker TEXT := 'marketplace_offer_id IS NOT NULL';
    v_marker_position INTEGER;
    v_offer_tail TEXT;
    v_guard TEXT :=
        ' AND translated_text IS NULL'
        || ' AND source_language IS NULL'
        || ' AND target_language IS NULL';
    v_new_expression TEXT;
    v_present INTEGER;
BEGIN
    SELECT pg_get_expr(conbin, conrelid)
    INTO v_expression
    FROM pg_constraint
    WHERE conrelid = 'public.nowv_messages'::regclass
      AND conname = 'nowv_messages_message_type_valid'
      AND contype = 'c';

    IF v_expression IS NULL THEN
        RAISE EXCEPTION 'Existing message type constraint not found.';
    END IF;

    IF position('message_type = ''marketplace_offer''::text' IN v_expression) = 0 THEN
        RAISE EXCEPTION 'Marketplace-offer branch not found in message constraint.';
    END IF;

    v_marker_position := position(v_marker IN v_expression);

    IF v_marker_position = 0
       OR position(v_marker IN substring(
            v_expression FROM v_marker_position + length(v_marker)
       )) > 0
    THEN
        RAISE EXCEPTION 'Unexpected marketplace-offer constraint structure.';
    END IF;

    v_offer_tail := substring(
        v_expression FROM v_marker_position + length(v_marker)
    );

    v_present :=
        (CASE WHEN position('translated_text IS NULL' IN v_offer_tail) > 0 THEN 1 ELSE 0 END)
        + (CASE WHEN position('source_language IS NULL' IN v_offer_tail) > 0 THEN 1 ELSE 0 END)
        + (CASE WHEN position('target_language IS NULL' IN v_offer_tail) > 0 THEN 1 ELSE 0 END);

    IF v_present = 3 THEN
        RETURN;
    ELSIF v_present <> 0 THEN
        RAISE EXCEPTION 'Marketplace-offer translation checks are only partially present.';
    END IF;

    v_new_expression := overlay(
        v_expression
        PLACING v_guard
        FROM v_marker_position + length(v_marker)
        FOR 0
    );

    ALTER TABLE public.nowv_messages
        DROP CONSTRAINT nowv_messages_message_type_valid;

    EXECUTE format(
        'ALTER TABLE public.nowv_messages '
        || 'ADD CONSTRAINT nowv_messages_message_type_valid CHECK (%s)',
        v_new_expression
    );
END;
$migration$;

COMMIT;
