BEGIN;

-- One product can have multiple independent negotiation rounds.
ALTER TABLE public.nowv_marketplace_negotiations
    ADD COLUMN round_number INTEGER NOT NULL DEFAULT 1
        CHECK (round_number >= 1);

ALTER TABLE public.nowv_marketplace_negotiations
    DROP CONSTRAINT nowv_marketplace_negotiations_thread_unique;

ALTER TABLE public.nowv_marketplace_negotiations
    ADD CONSTRAINT nowv_marketplace_negotiations_round_unique
        UNIQUE (
            conversation_id,
            product_id,
            buyer_id,
            seller_id,
            round_number
        );

-- A round's identity, including its round number, cannot be rewritten.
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
            NEW.conversation_id,
            NEW.product_id,
            NEW.buyer_id,
            NEW.seller_id,
            NEW.round_number,
            NEW.created_at
        ) IS DISTINCT FROM ROW(
            OLD.conversation_id,
            OLD.product_id,
            OLD.buyer_id,
            OLD.seller_id,
            OLD.round_number,
            OLD.created_at
        ) THEN
            RAISE EXCEPTION 'Negotiation identity is immutable.'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.status IS DISTINCT FROM OLD.status
           AND NOT (
               OLD.status = 'open'
               AND NEW.status IN ('agreed', 'closed')
           )
        THEN
            RAISE EXCEPTION 'Invalid negotiation status transition.'
                USING ERRCODE = '23514';
        END IF;
    END IF;

    NEW.updated_at := clock_timestamp();
    RETURN NEW;
END;
$$;

-- Serialize round selection/creation for the same conversation and product.
-- An agreed or closed round is never reopened; the next offer starts a new one.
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
    v_round_number INTEGER;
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
        RAISE EXCEPTION 'Conversation not found.'
            USING ERRCODE = 'P0002';
    END IF;

    v_seller_id := v_product.seller_id;

    IF v_seller_id = v_conversation.direct_user_low THEN
        v_buyer_id := v_conversation.direct_user_high;
    ELSIF v_seller_id = v_conversation.direct_user_high THEN
        v_buyer_id := v_conversation.direct_user_low;
    ELSE
        RAISE EXCEPTION
            'Product seller is not a participant in this conversation.'
            USING ERRCODE = 'P0002';
    END IF;

    IF p_actor_id = v_seller_id THEN
        v_recipient_id := v_buyer_id;
    ELSIF p_actor_id = v_buyer_id THEN
        v_recipient_id := v_seller_id;
    ELSE
        RAISE EXCEPTION 'Offer participant is invalid.'
            USING ERRCODE = 'P0002';
    END IF;

    PERFORM pg_advisory_xact_lock(
        hashtextextended(
            concat_ws(
                ':',
                p_conversation_id::TEXT,
                p_product_id::TEXT,
                v_buyer_id,
                v_seller_id
            ),
            0
        )
    );

    SELECT *
    INTO v_negotiation
    FROM public.nowv_marketplace_negotiations AS n
    WHERE n.conversation_id = p_conversation_id
      AND n.product_id = p_product_id
      AND n.buyer_id = v_buyer_id
      AND n.seller_id = v_seller_id
    ORDER BY n.round_number DESC
    LIMIT 1
    FOR UPDATE;

    IF NOT FOUND THEN
        v_round_number := 1;
    ELSIF v_negotiation.status = 'open' THEN
        NULL;
    ELSE
        v_round_number := v_negotiation.round_number + 1;
    END IF;

    IF NOT FOUND OR v_negotiation.status <> 'open' THEN
        INSERT INTO public.nowv_marketplace_negotiations (
            conversation_id,
            product_id,
            buyer_id,
            seller_id,
            round_number
        ) VALUES (
            p_conversation_id,
            p_product_id,
            v_buyer_id,
            v_seller_id,
            v_round_number
        )
        RETURNING * INTO v_negotiation;
    END IF;

    v_now := clock_timestamp();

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
        negotiation_id,
        parent_offer_id,
        offer_number,
        sender_id,
        recipient_id,
        quantity,
        unit_price,
        currency,
        note,
        status,
        expires_at
    ) VALUES (
        v_negotiation.negotiation_id,
        NULL,
        v_offer_number,
        p_actor_id,
        v_recipient_id,
        p_quantity,
        p_unit_price,
        p_currency,
        p_note,
        'pending',
        v_now + INTERVAL '48 hours'
    )
    RETURNING * INTO v_offer;

    INSERT INTO public.nowv_messages (
        conversation_id,
        sender_id,
        body,
        message_type,
        marketplace_offer_id
    ) VALUES (
        p_conversation_id,
        p_actor_id,
        'Structured offer',
        'marketplace_offer',
        v_offer.offer_id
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

-- A cart may contain one listed line and multiple accepted deal lines
-- for the same product. Each accepted offer remains independently removable.
ALTER TABLE public.nowv_cart_items
    DROP CONSTRAINT nowv_cart_items_product_unique;

CREATE UNIQUE INDEX nowv_cart_items_listed_product_unique_idx
    ON public.nowv_cart_items (cart_id, product_id)
    WHERE pricing_mode = 'listed';

-- Preserve the existing stock and active-product checks for listed items.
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

    INSERT INTO public.nowv_cart_items (
        cart_id,
        product_id,
        quantity,
        pricing_mode,
        marketplace_offer_id
    ) VALUES (
        v_cart_id,
        p_product_id,
        p_quantity,
        'listed',
        NULL
    )
    ON CONFLICT (cart_id, product_id) WHERE pricing_mode = 'listed'
    DO UPDATE SET
        quantity = EXCLUDED.quantity,
        updated_at = now()
    RETURNING cart_item_id INTO v_cart_item_id;

    UPDATE public.nowv_carts
    SET updated_at = now()
    WHERE cart_id = v_cart_id;

    RETURN v_cart_item_id;
END;
$$;

-- One cart line per accepted offer. Re-adding the same offer is idempotent.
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
        RAISE EXCEPTION 'Accepted offer not found.'
            USING ERRCODE = 'P0002';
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

    INSERT INTO public.nowv_cart_items (
        cart_id,
        product_id,
        quantity,
        pricing_mode,
        marketplace_offer_id
    ) VALUES (
        v_cart_id,
        v_negotiation.product_id,
        v_offer.quantity,
        'negotiated',
        v_offer.offer_id
    )
    ON CONFLICT (marketplace_offer_id)
        WHERE marketplace_offer_id IS NOT NULL
    DO UPDATE SET updated_at = now()
    RETURNING cart_item_id INTO v_cart_item_id;

    UPDATE public.nowv_carts
    SET updated_at = now()
    WHERE cart_id = v_cart_id;

    RETURN v_cart_item_id;
END;
$$;

REVOKE ALL ON FUNCTION public.nowv_create_marketplace_offer(
    TEXT, UUID, UUID, INTEGER, NUMERIC, TEXT, TEXT
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_create_marketplace_offer(
    TEXT, UUID, UUID, INTEGER, NUMERIC, TEXT, TEXT
) TO service_role;

REVOKE ALL ON FUNCTION public.nowv_set_marketplace_cart_item(
    TEXT, UUID, INTEGER
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_set_marketplace_cart_item(
    TEXT, UUID, INTEGER
) TO service_role;

REVOKE ALL ON FUNCTION public.nowv_add_accepted_marketplace_offer_to_cart(
    TEXT, UUID
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_add_accepted_marketplace_offer_to_cart(
    TEXT, UUID
) TO service_role;

COMMIT;
