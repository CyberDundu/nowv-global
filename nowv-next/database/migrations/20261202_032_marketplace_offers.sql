BEGIN;

-- Structured marketplace negotiation. Every offer is an immutable commercial
-- record; chat messages reference offers but never contain mutable terms.
CREATE TABLE public.nowv_marketplace_negotiations (
    negotiation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL
        REFERENCES public.nowv_conversations(conversation_id)
        ON DELETE CASCADE,
    product_id UUID NOT NULL
        REFERENCES public.nowv_marketplace_products(product_id)
        ON DELETE RESTRICT,
    buyer_id TEXT NOT NULL,
    seller_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'agreed', 'closed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT nowv_marketplace_negotiations_distinct_parties
        CHECK (buyer_id <> seller_id),
    CONSTRAINT nowv_marketplace_negotiations_buyer_participant
        FOREIGN KEY (conversation_id, buyer_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE,
    CONSTRAINT nowv_marketplace_negotiations_seller_participant
        FOREIGN KEY (conversation_id, seller_id)
        REFERENCES public.nowv_conversation_participants
            (conversation_id, user_id)
        ON DELETE CASCADE,
    CONSTRAINT nowv_marketplace_negotiations_thread_unique
        UNIQUE (conversation_id, product_id, buyer_id, seller_id),
    CONSTRAINT nowv_marketplace_negotiations_id_product_unique
        UNIQUE (negotiation_id, product_id)
);

CREATE INDEX nowv_marketplace_negotiations_buyer_updated_idx
    ON public.nowv_marketplace_negotiations (buyer_id, updated_at DESC);
CREATE INDEX nowv_marketplace_negotiations_seller_updated_idx
    ON public.nowv_marketplace_negotiations (seller_id, updated_at DESC);

CREATE TABLE public.nowv_marketplace_offers (
    offer_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    negotiation_id UUID NOT NULL
        REFERENCES public.nowv_marketplace_negotiations(negotiation_id)
        ON DELETE CASCADE,
    parent_offer_id UUID,
    offer_number INTEGER NOT NULL CHECK (offer_number >= 1),
    sender_id TEXT NOT NULL,
    recipient_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 10000),
    unit_price NUMERIC(20, 6) NOT NULL CHECK (unit_price > 0),
    currency TEXT NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    note TEXT CHECK (note IS NULL OR char_length(note) <= 500),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'accepted', 'rejected', 'countered', 'expired')),
    expires_at TIMESTAMPTZ NOT NULL DEFAULT (now() + INTERVAL '48 hours'),
    responded_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT nowv_marketplace_offers_distinct_parties
        CHECK (sender_id <> recipient_id),
    CONSTRAINT nowv_marketplace_offers_response_timestamp
        CHECK (
            (status = 'pending' AND responded_at IS NULL)
            OR (status <> 'pending' AND responded_at IS NOT NULL)
        ),
    CONSTRAINT nowv_marketplace_offers_expiry_after_creation
        CHECK (expires_at > created_at),
    CONSTRAINT nowv_marketplace_offers_number_unique
        UNIQUE (negotiation_id, offer_number),
    CONSTRAINT nowv_marketplace_offers_id_thread_unique
        UNIQUE (negotiation_id, offer_id),
    CONSTRAINT nowv_marketplace_offers_parent_same_thread
        FOREIGN KEY (negotiation_id, parent_offer_id)
        REFERENCES public.nowv_marketplace_offers (negotiation_id, offer_id)
        ON DELETE RESTRICT
);

CREATE INDEX nowv_marketplace_offers_thread_order_idx
    ON public.nowv_marketplace_offers (negotiation_id, offer_number);
CREATE UNIQUE INDEX nowv_marketplace_offers_one_pending_per_thread_idx
    ON public.nowv_marketplace_offers (negotiation_id)
    WHERE status = 'pending';
CREATE UNIQUE INDEX nowv_marketplace_offers_one_counter_per_parent_idx
    ON public.nowv_marketplace_offers (negotiation_id, parent_offer_id)
    WHERE parent_offer_id IS NOT NULL;

COMMENT ON TABLE public.nowv_marketplace_negotiations IS
    'One buyer/seller/product negotiation inside an existing direct conversation.';
COMMENT ON TABLE public.nowv_marketplace_offers IS
    'Immutable offer and counteroffer terms. Status is the only mutable commercial field.';
COMMENT ON COLUMN public.nowv_marketplace_offers.currency IS
    'The currency explicitly chosen for this offer; it may differ from the product listing currency.';
COMMENT ON COLUMN public.nowv_marketplace_offers.expires_at IS
    'Each offer expires 48 hours after creation using database time.';

ALTER TABLE public.nowv_marketplace_negotiations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.nowv_marketplace_offers ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE
    public.nowv_marketplace_negotiations,
    public.nowv_marketplace_offers
FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE
    public.nowv_marketplace_negotiations,
    public.nowv_marketplace_offers
TO service_role;

-- Ensure the negotiation's seller really owns the referenced product.
CREATE OR REPLACE FUNCTION public.nowv_validate_marketplace_negotiation_seller()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_seller_id TEXT;
BEGIN
    SELECT p.seller_id
    INTO v_seller_id
    FROM public.nowv_marketplace_products AS p
    WHERE p.product_id = NEW.product_id;

    IF NOT FOUND OR v_seller_id <> NEW.seller_id THEN
        RAISE EXCEPTION 'Negotiation product or seller is invalid.'
            USING ERRCODE = '23514';
    END IF;

    IF TG_OP = 'UPDATE' THEN
        IF ROW(
            NEW.conversation_id, NEW.product_id, NEW.buyer_id,
            NEW.seller_id, NEW.created_at
        ) IS DISTINCT FROM ROW(
            OLD.conversation_id, OLD.product_id, OLD.buyer_id,
            OLD.seller_id, OLD.created_at
        ) THEN
            RAISE EXCEPTION 'Negotiation identity is immutable.'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.status IS DISTINCT FROM OLD.status
           AND NOT (OLD.status = 'open' AND NEW.status IN ('agreed', 'closed'))
        THEN
            RAISE EXCEPTION 'Invalid negotiation status transition.'
                USING ERRCODE = '23514';
        END IF;
    END IF;

    NEW.updated_at := clock_timestamp();
    RETURN NEW;
END;
$$;

CREATE TRIGGER nowv_marketplace_negotiation_guard
BEFORE INSERT OR UPDATE ON public.nowv_marketplace_negotiations
FOR EACH ROW
EXECUTE FUNCTION public.nowv_validate_marketplace_negotiation_seller();

-- Counteroffers must point to the immediately preceding offer and reverse
-- sender/recipient. Offer terms cannot be rewritten after insertion.
CREATE OR REPLACE FUNCTION public.nowv_validate_marketplace_offer()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_buyer_id TEXT;
    v_seller_id TEXT;
    v_parent public.nowv_marketplace_offers%ROWTYPE;
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT n.buyer_id, n.seller_id
        INTO v_buyer_id, v_seller_id
        FROM public.nowv_marketplace_negotiations AS n
        WHERE n.negotiation_id = NEW.negotiation_id;

        IF NOT FOUND
           OR NEW.sender_id NOT IN (v_buyer_id, v_seller_id)
           OR NEW.recipient_id NOT IN (v_buyer_id, v_seller_id)
           OR NEW.sender_id = NEW.recipient_id
        THEN
            RAISE EXCEPTION 'Offer participants are invalid.'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.parent_offer_id IS NOT NULL THEN
            SELECT *
            INTO v_parent
            FROM public.nowv_marketplace_offers AS o
            WHERE o.negotiation_id = NEW.negotiation_id
              AND o.offer_id = NEW.parent_offer_id;

            IF NOT FOUND
               OR v_parent.status <> 'countered'
               OR v_parent.sender_id <> NEW.recipient_id
               OR v_parent.recipient_id <> NEW.sender_id
            THEN
                RAISE EXCEPTION 'Counteroffer does not match its parent offer.'
                    USING ERRCODE = '23514';
            END IF;
        END IF;

        RETURN NEW;
    END IF;

    IF ROW(
        NEW.offer_id, NEW.negotiation_id, NEW.parent_offer_id,
        NEW.offer_number, NEW.sender_id, NEW.recipient_id,
        NEW.quantity, NEW.unit_price, NEW.currency, NEW.note,
        NEW.expires_at, NEW.created_at
    ) IS DISTINCT FROM ROW(
        OLD.offer_id, OLD.negotiation_id, OLD.parent_offer_id,
        OLD.offer_number, OLD.sender_id, OLD.recipient_id,
        OLD.quantity, OLD.unit_price, OLD.currency, OLD.note,
        OLD.expires_at, OLD.created_at
    ) THEN
        RAISE EXCEPTION 'Offer terms are immutable.'
            USING ERRCODE = '23514';
    END IF;

    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF OLD.status <> 'pending'
           OR NEW.status NOT IN ('accepted', 'rejected', 'countered', 'expired')
           OR NEW.responded_at IS NULL
        THEN
            RAISE EXCEPTION 'Invalid offer status transition.'
                USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.responded_at IS DISTINCT FROM OLD.responded_at THEN
        RAISE EXCEPTION 'Offer response timestamp is immutable.'
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER nowv_marketplace_offer_guard
BEFORE INSERT OR UPDATE ON public.nowv_marketplace_offers
FOR EACH ROW
EXECUTE FUNCTION public.nowv_validate_marketplace_offer();

-- Offer cards are first-class chat timeline entries. Their source of truth is
-- the offer row; the message body is a fixed label, not commercial content.
ALTER TABLE public.nowv_messages
    ADD COLUMN marketplace_offer_id UUID
        REFERENCES public.nowv_marketplace_offers(offer_id)
        ON DELETE CASCADE;

DO $migration$
DECLARE
    v_existing_expression TEXT;
    v_offer_expression TEXT := $offer$
        message_type = 'marketplace_offer'
        AND body = 'Structured offer'
        AND marketplace_offer_id IS NOT NULL
        AND shared_product_snapshot IS NULL
        AND audio_storage_path IS NULL
        AND audio_mime_type IS NULL
        AND audio_duration_ms IS NULL
        AND transcription IS NULL
        AND transcription_language IS NULL
        AND translated_text IS NULL
        AND source_language IS NULL
        AND target_language IS NULL
        AND translated_audio_storage_path IS NULL
        AND translated_audio_mime_type IS NULL
        AND translated_audio_available = FALSE
        AND translated_text_audio_storage_path IS NULL
        AND translated_text_audio_mime_type IS NULL
        AND translated_text_audio_available = FALSE
        AND attachment_storage_path IS NULL
        AND attachment_mime_type IS NULL
        AND attachment_filename IS NULL
        AND attachment_size_bytes IS NULL
        AND attachment_kind IS NULL
        AND attachment_caption IS NULL
        AND reply_to_message_id IS NULL
        AND forwarded_from_message_id IS NULL
    $offer$;
BEGIN
    SELECT pg_get_expr(conbin, conrelid)
    INTO v_existing_expression
    FROM pg_constraint
    WHERE conrelid = 'public.nowv_messages'::regclass
      AND conname = 'nowv_messages_message_type_valid'
      AND contype = 'c';

    IF v_existing_expression IS NULL THEN
        RAISE EXCEPTION 'Existing message type constraint not found.';
    END IF;

    ALTER TABLE public.nowv_messages
        DROP CONSTRAINT nowv_messages_message_type_valid;

    EXECUTE format(
        'ALTER TABLE public.nowv_messages '
        || 'ADD CONSTRAINT nowv_messages_message_type_valid '
        || 'CHECK (((%s) AND marketplace_offer_id IS NULL) OR (%s))',
        v_existing_expression,
        v_offer_expression
    );
END;
$migration$;

CREATE UNIQUE INDEX nowv_messages_one_offer_card_idx
    ON public.nowv_messages (marketplace_offer_id)
    WHERE marketplace_offer_id IS NOT NULL;
CREATE INDEX nowv_messages_offer_cards_conversation_created_idx
    ON public.nowv_messages (conversation_id, created_at DESC, message_id DESC)
    WHERE message_type = 'marketplace_offer';


-- Preserve the incoming-message notification contract and expose structured
-- offer IDs so clients can load and render offer cards in the chat timeline.
CREATE OR REPLACE FUNCTION public.nowv_get_incoming_messages(
    p_user_id TEXT,
    p_after_created_at TIMESTAMPTZ DEFAULT NULL,
    p_after_message_id UUID DEFAULT NULL,
    p_limit INTEGER DEFAULT 100
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_server_time TIMESTAMPTZ := clock_timestamp();
    v_messages JSONB;
BEGIN
    IF p_user_id IS NULL
       OR btrim(p_user_id) = ''
       OR p_limit IS NULL
       OR p_limit < 1
       OR p_limit > 100
       OR ((p_after_created_at IS NULL) <> (p_after_message_id IS NULL))
    THEN
        RAISE EXCEPTION 'Invalid incoming message query.';
    END IF;

    SELECT COALESCE(
        jsonb_agg(
            to_jsonb(message_row)
            ORDER BY message_row.created_at, message_row.message_id
        ),
        '[]'::jsonb
    )
    INTO v_messages
    FROM (
        SELECT
            m.message_id,
            m.conversation_id,
            m.sender_id,
            u.display_name AS sender_display_name,
            CASE
                WHEN m.deleted_at IS NULL THEN m.body
                ELSE 'This message was deleted'
            END AS body,
            m.message_type,
            m.marketplace_offer_id,
            m.audio_duration_ms,
            m.transcription,
            m.transcription_language,
            m.translated_text,
            m.source_language,
            m.target_language,
            m.translated_audio_available,
            m.attachment_mime_type,
            m.attachment_filename,
            m.attachment_size_bytes,
            m.attachment_kind,
            m.attachment_caption,
            CASE
                WHEN m.deleted_at IS NULL THEN m.shared_product_snapshot
                ELSE NULL
            END AS shared_product_snapshot,
            m.deleted_at,
            m.created_at
        FROM public.nowv_conversation_participants AS mine
        JOIN public.nowv_messages AS m
          ON m.conversation_id = mine.conversation_id
        JOIN public.nowv_users AS u
          ON u.nowv_id = m.sender_id
        WHERE mine.user_id = p_user_id
          AND m.sender_id <> p_user_id
          AND p_after_created_at IS NOT NULL
          AND (m.created_at, m.message_id)
              > (p_after_created_at, p_after_message_id)
        ORDER BY m.created_at, m.message_id
        LIMIT p_limit
    ) AS message_row;

    RETURN jsonb_build_object(
        'server_time', v_server_time,
        'messages', v_messages
    );
END;
$$;

REVOKE ALL ON FUNCTION public.nowv_get_incoming_messages(
    TEXT, TIMESTAMPTZ, UUID, INTEGER
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_get_incoming_messages(
    TEXT, TIMESTAMPTZ, UUID, INTEGER
) TO service_role;

-- Keep a structured offer message in history permanently. Other message types
-- retain the existing sender-only soft-delete behaviour.
CREATE OR REPLACE FUNCTION public.nowv_delete_message(
    p_user_id TEXT,
    p_conversation_id UUID,
    p_message_id UUID
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_message public.nowv_messages%ROWTYPE;
BEGIN
    IF p_user_id IS NULL OR btrim(p_user_id) = '' THEN
        RAISE EXCEPTION 'Invalid message deletion.'
            USING ERRCODE = '22023';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_conversation_participants
        WHERE conversation_id = p_conversation_id
          AND user_id = p_user_id
    ) THEN
        RAISE EXCEPTION 'Message not found.' USING ERRCODE = 'P0002';
    END IF;

    SELECT *
    INTO v_message
    FROM public.nowv_messages
    WHERE conversation_id = p_conversation_id
      AND message_id = p_message_id
      AND sender_id = p_user_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Message not found or cannot be deleted.'
            USING ERRCODE = 'P0002';
    END IF;

    IF v_message.message_type = 'marketplace_offer' THEN
        RAISE EXCEPTION 'Structured offer cards cannot be deleted.'
            USING ERRCODE = '42501';
    END IF;

    IF v_message.deleted_at IS NULL THEN
        UPDATE public.nowv_messages
        SET deleted_at = clock_timestamp()
        WHERE conversation_id = p_conversation_id
          AND message_id = p_message_id
        RETURNING * INTO v_message;
    END IF;

    RETURN jsonb_build_object(
        'message_id', v_message.message_id,
        'deleted_at', v_message.deleted_at,
        'audio_storage_path', v_message.audio_storage_path,
        'translated_audio_storage_path', v_message.translated_audio_storage_path,
        'translated_text_audio_storage_path',
            v_message.translated_text_audio_storage_path,
        'attachment_storage_path', v_message.attachment_storage_path
    );
END;
$$;

-- Create an initial offer or start a new round after a rejection/expiry.
-- The caller identity is supplied only by the authenticated backend session.
CREATE OR REPLACE FUNCTION public.nowv_create_marketplace_offer(
    p_actor_id TEXT,
    p_conversation_id UUID,
    p_product_id UUID,
    p_quantity INTEGER,
    p_unit_price NUMERIC,
    p_currency TEXT,
    p_note TEXT DEFAULT NULL
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_product public.nowv_marketplace_products%ROWTYPE;
    v_conversation public.nowv_conversations%ROWTYPE;
    v_negotiation public.nowv_marketplace_negotiations%ROWTYPE;
    v_offer public.nowv_marketplace_offers%ROWTYPE;
    v_buyer_id TEXT;
    v_seller_id TEXT;
    v_recipient_id TEXT;
    v_offer_number INTEGER;
    v_message_id UUID;
    v_now TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF p_actor_id IS NULL OR btrim(p_actor_id) = ''
       OR p_quantity IS NULL OR p_quantity NOT BETWEEN 1 AND 10000
       OR p_unit_price IS NULL OR p_unit_price <= 0
       OR p_unit_price > 99999999999999.999999
       OR p_unit_price <> round(p_unit_price, 6)
       OR p_currency IS NULL OR p_currency !~ '^[A-Z]{3}$'
       OR (p_note IS NOT NULL AND char_length(p_note) > 500)
    THEN
        RAISE EXCEPTION 'Invalid marketplace offer terms.'
            USING ERRCODE = '22023';
    END IF;

    SELECT *
    INTO v_product
    FROM public.nowv_marketplace_products AS p
    WHERE p.product_id = p_product_id
      AND p.status = 'active'
    FOR SHARE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Product not found or no longer active.'
            USING ERRCODE = 'P0002';
    END IF;

    SELECT *
    INTO v_conversation
    FROM public.nowv_conversations AS c
    WHERE c.conversation_id = p_conversation_id;

    IF NOT FOUND
       OR p_actor_id NOT IN (
            v_conversation.direct_user_low,
            v_conversation.direct_user_high
       )
    THEN
        RAISE EXCEPTION 'Conversation not found.' USING ERRCODE = 'P0002';
    END IF;

    v_seller_id := v_product.seller_id;
    IF v_seller_id = v_conversation.direct_user_low THEN
        v_buyer_id := v_conversation.direct_user_high;
    ELSIF v_seller_id = v_conversation.direct_user_high THEN
        v_buyer_id := v_conversation.direct_user_low;
    ELSE
        RAISE EXCEPTION 'Product seller is not a participant in this conversation.'
            USING ERRCODE = 'P0002';
    END IF;

    IF p_actor_id = v_seller_id THEN
        v_recipient_id := v_buyer_id;
    ELSIF p_actor_id = v_buyer_id THEN
        v_recipient_id := v_seller_id;
    ELSE
        RAISE EXCEPTION 'Offer participant is invalid.' USING ERRCODE = 'P0002';
    END IF;

    INSERT INTO public.nowv_marketplace_negotiations (
        conversation_id, product_id, buyer_id, seller_id
    ) VALUES (
        p_conversation_id, p_product_id, v_buyer_id, v_seller_id
    )
    ON CONFLICT (conversation_id, product_id, buyer_id, seller_id)
    DO NOTHING;

    SELECT *
    INTO v_negotiation
    FROM public.nowv_marketplace_negotiations AS n
    WHERE n.conversation_id = p_conversation_id
      AND n.product_id = p_product_id
      AND n.buyer_id = v_buyer_id
      AND n.seller_id = v_seller_id
    FOR UPDATE;

    -- Refresh time after waiting for the negotiation lock.
    v_now := clock_timestamp();

    IF v_negotiation.status <> 'open' THEN
        RAISE EXCEPTION 'This negotiation has already been agreed or closed.'
            USING ERRCODE = 'P0001';
    END IF;

    UPDATE public.nowv_marketplace_offers
    SET status = 'expired', responded_at = v_now
    WHERE negotiation_id = v_negotiation.negotiation_id
      AND status = 'pending'
      AND expires_at <= v_now;

    IF EXISTS (
        SELECT 1
        FROM public.nowv_marketplace_offers AS o
        WHERE o.negotiation_id = v_negotiation.negotiation_id
          AND o.status = 'pending'
    ) THEN
        RAISE EXCEPTION 'An offer is already awaiting a response.'
            USING ERRCODE = 'P0001';
    END IF;

    SELECT COALESCE(MAX(o.offer_number), 0) + 1
    INTO v_offer_number
    FROM public.nowv_marketplace_offers AS o
    WHERE o.negotiation_id = v_negotiation.negotiation_id;

    INSERT INTO public.nowv_marketplace_offers (
        negotiation_id, parent_offer_id, offer_number,
        sender_id, recipient_id, quantity, unit_price, currency,
        note, status, expires_at
    ) VALUES (
        v_negotiation.negotiation_id, NULL, v_offer_number,
        p_actor_id, v_recipient_id, p_quantity, p_unit_price, p_currency,
        p_note, 'pending', v_now + INTERVAL '48 hours'
    )
    RETURNING * INTO v_offer;

    INSERT INTO public.nowv_messages (
        conversation_id, sender_id, body, message_type, marketplace_offer_id
    ) VALUES (
        p_conversation_id, p_actor_id, 'Structured offer',
        'marketplace_offer', v_offer.offer_id
    )
    RETURNING message_id INTO v_message_id;

    UPDATE public.nowv_marketplace_negotiations
    SET updated_at = v_now
    WHERE negotiation_id = v_negotiation.negotiation_id
    RETURNING * INTO v_negotiation;

    UPDATE public.nowv_conversations
    SET updated_at = v_now
    WHERE conversation_id = p_conversation_id;

    RETURN jsonb_build_object(
        'result', 'created',
        'negotiation', to_jsonb(v_negotiation),
        'offer', to_jsonb(v_offer),
        'message_id', v_message_id
    );
END;
$$;

-- Accept, reject or counter the current offer. Locking the negotiation row
-- serializes competing responses so only one can win.
CREATE OR REPLACE FUNCTION public.nowv_respond_marketplace_offer(
    p_actor_id TEXT,
    p_offer_id UUID,
    p_action TEXT,
    p_quantity INTEGER DEFAULT NULL,
    p_unit_price NUMERIC DEFAULT NULL,
    p_currency TEXT DEFAULT NULL,
    p_note TEXT DEFAULT NULL
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_negotiation public.nowv_marketplace_negotiations%ROWTYPE;
    v_offer public.nowv_marketplace_offers%ROWTYPE;
    v_new_offer public.nowv_marketplace_offers%ROWTYPE;
    v_offer_number INTEGER;
    v_message_id UUID;
    v_now TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF p_actor_id IS NULL OR btrim(p_actor_id) = ''
       OR p_action IS NULL
       OR p_action NOT IN ('accept', 'reject', 'counter')
    THEN
        RAISE EXCEPTION 'Invalid marketplace offer action.'
            USING ERRCODE = '22023';
    END IF;

    SELECT n.*
    INTO v_negotiation
    FROM public.nowv_marketplace_negotiations AS n
    JOIN public.nowv_marketplace_offers AS o
      ON o.negotiation_id = n.negotiation_id
    WHERE o.offer_id = p_offer_id
    FOR UPDATE OF n;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Offer not found.' USING ERRCODE = 'P0002';
    END IF;

    SELECT *
    INTO v_offer
    FROM public.nowv_marketplace_offers AS o
    WHERE o.offer_id = p_offer_id
      AND o.negotiation_id = v_negotiation.negotiation_id
    FOR UPDATE;

    -- Refresh time after acquiring both locks, before checking expiry.
    v_now := clock_timestamp();

    IF p_actor_id <> v_offer.recipient_id THEN
        RAISE EXCEPTION 'Only the offer recipient can respond.'
            USING ERRCODE = '42501';
    END IF;

    IF v_offer.status <> 'pending' THEN
        RAISE EXCEPTION 'This offer is no longer awaiting a response.'
            USING ERRCODE = 'P0001';
    END IF;

    IF v_offer.expires_at <= v_now THEN
        UPDATE public.nowv_marketplace_offers
        SET status = 'expired', responded_at = v_now
        WHERE offer_id = v_offer.offer_id
        RETURNING * INTO v_offer;

        UPDATE public.nowv_marketplace_negotiations
        SET updated_at = v_now
        WHERE negotiation_id = v_negotiation.negotiation_id;

        RETURN jsonb_build_object(
            'result', 'expired',
            'negotiation_id', v_negotiation.negotiation_id,
            'offer', to_jsonb(v_offer)
        );
    END IF;

    IF p_action = 'accept' THEN
        UPDATE public.nowv_marketplace_offers
        SET status = 'accepted', responded_at = v_now
        WHERE offer_id = v_offer.offer_id
        RETURNING * INTO v_offer;

        UPDATE public.nowv_marketplace_negotiations
        SET status = 'agreed', updated_at = v_now
        WHERE negotiation_id = v_negotiation.negotiation_id
        RETURNING * INTO v_negotiation;

        RETURN jsonb_build_object(
            'result', 'accepted',
            'negotiation', to_jsonb(v_negotiation),
            'offer', to_jsonb(v_offer)
        );
    END IF;

    IF p_action = 'reject' THEN
        UPDATE public.nowv_marketplace_offers
        SET status = 'rejected', responded_at = v_now
        WHERE offer_id = v_offer.offer_id
        RETURNING * INTO v_offer;

        UPDATE public.nowv_marketplace_negotiations
        SET updated_at = v_now
        WHERE negotiation_id = v_negotiation.negotiation_id
        RETURNING * INTO v_negotiation;

        RETURN jsonb_build_object(
            'result', 'rejected',
            'negotiation', to_jsonb(v_negotiation),
            'offer', to_jsonb(v_offer)
        );
    END IF;

    IF p_quantity IS NULL OR p_quantity NOT BETWEEN 1 AND 10000
       OR p_unit_price IS NULL OR p_unit_price <= 0
       OR p_unit_price > 99999999999999.999999
       OR p_unit_price <> round(p_unit_price, 6)
       OR p_currency IS NULL OR p_currency !~ '^[A-Z]{3}$'
       OR (p_note IS NOT NULL AND char_length(p_note) > 500)
    THEN
        RAISE EXCEPTION 'Invalid counteroffer terms.' USING ERRCODE = '22023';
    END IF;

    UPDATE public.nowv_marketplace_offers
    SET status = 'countered', responded_at = v_now
    WHERE offer_id = v_offer.offer_id
    RETURNING * INTO v_offer;

    SELECT COALESCE(MAX(o.offer_number), 0) + 1
    INTO v_offer_number
    FROM public.nowv_marketplace_offers AS o
    WHERE o.negotiation_id = v_negotiation.negotiation_id;

    INSERT INTO public.nowv_marketplace_offers (
        negotiation_id, parent_offer_id, offer_number,
        sender_id, recipient_id, quantity, unit_price, currency,
        note, status, expires_at
    ) VALUES (
        v_negotiation.negotiation_id, v_offer.offer_id, v_offer_number,
        p_actor_id, v_offer.sender_id, p_quantity, p_unit_price, p_currency,
        p_note, 'pending', v_now + INTERVAL '48 hours'
    )
    RETURNING * INTO v_new_offer;

    INSERT INTO public.nowv_messages (
        conversation_id, sender_id, body, message_type, marketplace_offer_id
    ) VALUES (
        v_negotiation.conversation_id, p_actor_id, 'Structured offer',
        'marketplace_offer', v_new_offer.offer_id
    )
    RETURNING message_id INTO v_message_id;

    UPDATE public.nowv_marketplace_negotiations
    SET updated_at = v_now
    WHERE negotiation_id = v_negotiation.negotiation_id
    RETURNING * INTO v_negotiation;

    UPDATE public.nowv_conversations
    SET updated_at = v_now
    WHERE conversation_id = v_negotiation.conversation_id;

    RETURN jsonb_build_object(
        'result', 'countered',
        'negotiation', to_jsonb(v_negotiation),
        'previous_offer', to_jsonb(v_offer),
        'offer', to_jsonb(v_new_offer),
        'message_id', v_message_id
    );
END;
$$;

-- Read negotiation history and lazily expire pending offers using database time.
CREATE OR REPLACE FUNCTION public.nowv_get_marketplace_negotiation(
    p_actor_id TEXT,
    p_negotiation_id UUID
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_negotiation public.nowv_marketplace_negotiations%ROWTYPE;
    v_offers JSONB;
    v_expired_count INTEGER := 0;
    v_now TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF p_actor_id IS NULL OR btrim(p_actor_id) = '' THEN
        RAISE EXCEPTION 'Invalid negotiation lookup.' USING ERRCODE = '22023';
    END IF;

    SELECT *
    INTO v_negotiation
    FROM public.nowv_marketplace_negotiations AS n
    WHERE n.negotiation_id = p_negotiation_id
      AND p_actor_id IN (n.buyer_id, n.seller_id)
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Negotiation not found.' USING ERRCODE = 'P0002';
    END IF;

    -- Refresh time after waiting for the negotiation lock.
    v_now := clock_timestamp();

    UPDATE public.nowv_marketplace_offers
    SET status = 'expired', responded_at = v_now
    WHERE negotiation_id = v_negotiation.negotiation_id
      AND status = 'pending'
      AND expires_at <= v_now;

    GET DIAGNOSTICS v_expired_count = ROW_COUNT;

    -- Preserve the loaded row when no offers needed expiration.
    IF v_expired_count > 0 THEN
        UPDATE public.nowv_marketplace_negotiations
        SET updated_at = v_now
        WHERE negotiation_id = v_negotiation.negotiation_id
        RETURNING * INTO v_negotiation;
    END IF;

    SELECT COALESCE(
        jsonb_agg(to_jsonb(o) ORDER BY o.offer_number),
        '[]'::jsonb
    )
    INTO v_offers
    FROM public.nowv_marketplace_offers AS o
    WHERE o.negotiation_id = v_negotiation.negotiation_id;

    RETURN jsonb_build_object(
        'negotiation', to_jsonb(v_negotiation),
        'offers', v_offers
    );
END;
$$;

REVOKE ALL ON FUNCTION public.nowv_create_marketplace_offer(
    TEXT, UUID, UUID, INTEGER, NUMERIC, TEXT, TEXT
) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.nowv_respond_marketplace_offer(
    TEXT, UUID, TEXT, INTEGER, NUMERIC, TEXT, TEXT
) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.nowv_get_marketplace_negotiation(
    TEXT, UUID
) FROM PUBLIC, anon, authenticated;
GRANT UPDATE (updated_at) ON TABLE public.nowv_conversations TO service_role;
GRANT EXECUTE ON FUNCTION public.nowv_create_marketplace_offer(
    TEXT, UUID, UUID, INTEGER, NUMERIC, TEXT, TEXT
) TO service_role;
GRANT EXECUTE ON FUNCTION public.nowv_respond_marketplace_offer(
    TEXT, UUID, TEXT, INTEGER, NUMERIC, TEXT, TEXT
) TO service_role;
GRANT EXECUTE ON FUNCTION public.nowv_get_marketplace_negotiation(
    TEXT, UUID
) TO service_role;

-- Accepted offer terms are the authoritative source for negotiated cart lines.
ALTER TABLE public.nowv_cart_items
    ADD COLUMN marketplace_offer_id UUID
        REFERENCES public.nowv_marketplace_offers(offer_id)
        ON DELETE RESTRICT,
    ADD CONSTRAINT nowv_cart_items_pricing_offer_consistent
        CHECK (
            (pricing_mode = 'listed' AND marketplace_offer_id IS NULL)
            OR (pricing_mode = 'negotiated' AND marketplace_offer_id IS NOT NULL)
        );

CREATE UNIQUE INDEX nowv_cart_items_marketplace_offer_unique_idx
    ON public.nowv_cart_items (marketplace_offer_id)
    WHERE marketplace_offer_id IS NOT NULL;

COMMENT ON COLUMN public.nowv_cart_items.marketplace_offer_id IS
    'Accepted immutable offer establishing the negotiated quantity, unit price and currency.';

CREATE OR REPLACE FUNCTION public.nowv_validate_marketplace_cart_offer()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_buyer_id TEXT;
    v_offer_quantity INTEGER;
    v_offer_status TEXT;
    v_offer_product_id UUID;
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.pricing_mode = 'negotiated'
       AND ROW(NEW.pricing_mode, NEW.marketplace_offer_id, NEW.quantity,
               NEW.product_id, NEW.cart_id)
           IS DISTINCT FROM
           ROW(OLD.pricing_mode, OLD.marketplace_offer_id, OLD.quantity,
               OLD.product_id, OLD.cart_id)
    THEN
        RAISE EXCEPTION 'Accepted negotiated cart terms cannot be changed.'
            USING ERRCODE = 'P0004';
    END IF;

    IF NEW.pricing_mode = 'listed' THEN
        IF NEW.marketplace_offer_id IS NOT NULL THEN
            RAISE EXCEPTION 'Listed cart items cannot reference an offer.'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    SELECT c.buyer_id
    INTO v_buyer_id
    FROM public.nowv_carts AS c
    WHERE c.cart_id = NEW.cart_id
      AND c.status = 'active';

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Active buyer cart not found.' USING ERRCODE = 'P0002';
    END IF;

    SELECT o.quantity, o.status, n.product_id
    INTO v_offer_quantity, v_offer_status, v_offer_product_id
    FROM public.nowv_marketplace_offers AS o
    JOIN public.nowv_marketplace_negotiations AS n
      ON n.negotiation_id = o.negotiation_id
    WHERE o.offer_id = NEW.marketplace_offer_id
      AND n.buyer_id = v_buyer_id;

    IF NOT FOUND OR v_offer_status <> 'accepted'
       OR v_offer_product_id <> NEW.product_id
       OR v_offer_quantity <> NEW.quantity
    THEN
        RAISE EXCEPTION 'Negotiated cart item must match an accepted buyer offer.'
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER nowv_cart_item_offer_guard
BEFORE INSERT OR UPDATE ON public.nowv_cart_items
FOR EACH ROW
EXECUTE FUNCTION public.nowv_validate_marketplace_cart_offer();

-- Replace the listed-price quantity RPC so it cannot overwrite an accepted
-- negotiated line. Existing stock validation and PUT semantics are retained.
CREATE OR REPLACE FUNCTION public.nowv_set_marketplace_cart_item(
    p_buyer_id TEXT,
    p_product_id UUID,
    p_quantity INTEGER
)
RETURNS UUID
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_availability TEXT;
    v_available_quantity INTEGER;
    v_cart_id UUID;
    v_cart_item_id UUID;
    v_existing_pricing_mode TEXT;
BEGIN
    IF p_quantity IS NULL OR p_quantity < 1 OR p_quantity > 10000 THEN
        RAISE EXCEPTION 'Cart quantity must be between 1 and 10000.'
            USING ERRCODE = '22023';
    END IF;

    SELECT product.availability_status, product.available_quantity
    INTO v_availability, v_available_quantity
    FROM public.nowv_marketplace_products AS product
    WHERE product.product_id = p_product_id
      AND product.status = 'active'
    FOR SHARE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Product not found or no longer active.'
            USING ERRCODE = 'P0002';
    END IF;

    IF v_availability = 'out_of_stock' THEN
        RAISE EXCEPTION 'This product is currently out of stock.'
            USING ERRCODE = 'P0001';
    END IF;

    IF v_availability = 'in_stock'
       AND p_quantity > v_available_quantity
    THEN
        RAISE EXCEPTION 'Requested quantity exceeds available stock.'
            USING ERRCODE = 'P0003';
    END IF;

    INSERT INTO public.nowv_carts (buyer_id, status)
    VALUES (p_buyer_id, 'active')
    ON CONFLICT (buyer_id) WHERE status = 'active'
    DO UPDATE SET updated_at = now()
    RETURNING cart_id INTO v_cart_id;

    SELECT item.pricing_mode
    INTO v_existing_pricing_mode
    FROM public.nowv_cart_items AS item
    WHERE item.cart_id = v_cart_id
      AND item.product_id = p_product_id
    FOR UPDATE;

    IF v_existing_pricing_mode = 'negotiated' THEN
        RAISE EXCEPTION 'Accepted negotiated cart terms cannot be changed here.'
            USING ERRCODE = 'P0004';
    END IF;

    INSERT INTO public.nowv_cart_items (
        cart_id, product_id, quantity, pricing_mode, marketplace_offer_id
    ) VALUES (
        v_cart_id, p_product_id, p_quantity, 'listed', NULL
    )
    ON CONFLICT (cart_id, product_id)
    DO UPDATE SET
        quantity = EXCLUDED.quantity,
        pricing_mode = 'listed',
        marketplace_offer_id = NULL,
        updated_at = now()
    RETURNING cart_item_id INTO v_cart_item_id;

    UPDATE public.nowv_carts
    SET updated_at = now()
    WHERE cart_id = v_cart_id;

    RETURN v_cart_item_id;
END;
$$;

CREATE OR REPLACE FUNCTION public.nowv_add_accepted_marketplace_offer_to_cart(
    p_buyer_id TEXT,
    p_offer_id UUID
)
RETURNS UUID
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_negotiation public.nowv_marketplace_negotiations%ROWTYPE;
    v_offer public.nowv_marketplace_offers%ROWTYPE;
    v_availability TEXT;
    v_available_quantity INTEGER;
    v_cart_id UUID;
    v_cart_item_id UUID;
    v_existing_offer_id UUID;
    v_existing_pricing_mode TEXT;
BEGIN
    IF p_buyer_id IS NULL OR btrim(p_buyer_id) = '' THEN
        RAISE EXCEPTION 'Invalid buyer.' USING ERRCODE = '22023';
    END IF;

    SELECT n.*
    INTO v_negotiation
    FROM public.nowv_marketplace_negotiations AS n
    JOIN public.nowv_marketplace_offers AS o
      ON o.negotiation_id = n.negotiation_id
    WHERE o.offer_id = p_offer_id
      AND o.status = 'accepted'
      AND n.buyer_id = p_buyer_id
    FOR SHARE OF n;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Accepted offer not found for this buyer.'
            USING ERRCODE = 'P0002';
    END IF;

    SELECT *
    INTO v_offer
    FROM public.nowv_marketplace_offers AS o
    WHERE o.offer_id = p_offer_id
      AND o.negotiation_id = v_negotiation.negotiation_id
      AND o.status = 'accepted'
    FOR SHARE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Accepted offer not found.' USING ERRCODE = 'P0002';
    END IF;

    SELECT p.availability_status, p.available_quantity
    INTO v_availability, v_available_quantity
    FROM public.nowv_marketplace_products AS p
    WHERE p.product_id = v_negotiation.product_id
      AND p.status = 'active'
    FOR SHARE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Product not found or no longer active.'
            USING ERRCODE = 'P0002';
    END IF;

    IF v_availability = 'out_of_stock' THEN
        RAISE EXCEPTION 'This product is currently out of stock.'
            USING ERRCODE = 'P0001';
    END IF;

    IF v_availability = 'in_stock'
       AND v_offer.quantity > v_available_quantity
    THEN
        RAISE EXCEPTION 'Accepted offer quantity exceeds available stock.'
            USING ERRCODE = 'P0003';
    END IF;

    INSERT INTO public.nowv_carts (buyer_id, status)
    VALUES (p_buyer_id, 'active')
    ON CONFLICT (buyer_id) WHERE status = 'active'
    DO UPDATE SET updated_at = now()
    RETURNING cart_id INTO v_cart_id;

    SELECT item.pricing_mode, item.marketplace_offer_id
    INTO v_existing_pricing_mode, v_existing_offer_id
    FROM public.nowv_cart_items AS item
    WHERE item.cart_id = v_cart_id
      AND item.product_id = v_negotiation.product_id
    FOR UPDATE;

    IF v_existing_pricing_mode = 'negotiated'
       AND v_existing_offer_id IS DISTINCT FROM v_offer.offer_id
    THEN
        RAISE EXCEPTION 'Another accepted offer is already in this cart for this product.'
            USING ERRCODE = 'P0005';
    END IF;

    INSERT INTO public.nowv_cart_items (
        cart_id, product_id, quantity, pricing_mode, marketplace_offer_id
    ) VALUES (
        v_cart_id, v_negotiation.product_id, v_offer.quantity,
        'negotiated', v_offer.offer_id
    )
    ON CONFLICT (cart_id, product_id)
    DO UPDATE SET
        quantity = EXCLUDED.quantity,
        pricing_mode = 'negotiated',
        marketplace_offer_id = EXCLUDED.marketplace_offer_id,
        updated_at = now()
    RETURNING cart_item_id INTO v_cart_item_id;

    UPDATE public.nowv_carts
    SET updated_at = now()
    WHERE cart_id = v_cart_id;

    RETURN v_cart_item_id;
END;
$$;

REVOKE ALL ON FUNCTION public.nowv_add_accepted_marketplace_offer_to_cart(
    TEXT, UUID
) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.nowv_add_accepted_marketplace_offer_to_cart(
    TEXT, UUID
) TO service_role;

COMMIT;
