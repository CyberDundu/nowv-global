BEGIN;

-- A product may have one listed-price line and any number of
-- independently negotiated lines in the same buyer cart.
ALTER TABLE public.nowv_cart_items
    DROP CONSTRAINT IF EXISTS nowv_cart_items_product_unique;

CREATE UNIQUE INDEX IF NOT EXISTS nowv_cart_items_listed_product_unique_idx
    ON public.nowv_cart_items (cart_id, product_id)
    WHERE pricing_mode = 'listed';

-- Negotiated lines remain individually unique by accepted offer.
-- This index already exists from migration 032; retain it as the
-- authoritative uniqueness rule for negotiated lines.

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
    IF p_buyer_id IS NULL OR btrim(p_buyer_id) = ''
       OR p_product_id IS NULL
    THEN
        RAISE EXCEPTION 'Invalid cart item request.'
            USING ERRCODE = '22023';
    END IF;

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

    -- Only the listed-price line can be updated by this operation.
    INSERT INTO public.nowv_cart_items (
        cart_id, product_id, quantity, pricing_mode, marketplace_offer_id
    )
    VALUES (
        v_cart_id, p_product_id, p_quantity, 'listed', NULL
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

REVOKE ALL ON FUNCTION
    public.nowv_set_marketplace_cart_item(TEXT, UUID, INTEGER)
    FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION
    public.nowv_set_marketplace_cart_item(TEXT, UUID, INTEGER)
    TO service_role;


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
    IF p_buyer_id IS NULL OR btrim(p_buyer_id) = ''
       OR p_offer_id IS NULL
    THEN
        RAISE EXCEPTION 'Invalid buyer or offer.'
            USING ERRCODE = '22023';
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

    -- A different accepted offer gets a different line, even when its
    -- product matches another listed or negotiated line.
    -- Re-adding the same offer is idempotent.
    INSERT INTO public.nowv_cart_items (
        cart_id, product_id, quantity, pricing_mode, marketplace_offer_id
    )
    VALUES (
        v_cart_id,
        v_negotiation.product_id,
        v_offer.quantity,
        'negotiated',
        v_offer.offer_id
    )
    ON CONFLICT (marketplace_offer_id)
        WHERE marketplace_offer_id IS NOT NULL
    DO NOTHING
    RETURNING cart_item_id INTO v_cart_item_id;

    IF v_cart_item_id IS NULL THEN
        SELECT item.cart_item_id
        INTO v_cart_item_id
        FROM public.nowv_cart_items AS item
        WHERE item.cart_id = v_cart_id
          AND item.marketplace_offer_id = v_offer.offer_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Accepted offer is already attached to another cart.'
                USING ERRCODE = 'P0005';
        END IF;
    END IF;

    UPDATE public.nowv_carts
    SET updated_at = now()
    WHERE cart_id = v_cart_id;

    RETURN v_cart_item_id;
END;
$$;

REVOKE ALL ON FUNCTION
    public.nowv_add_accepted_marketplace_offer_to_cart(TEXT, UUID)
    FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION
    public.nowv_add_accepted_marketplace_offer_to_cart(TEXT, UUID)
    TO service_role;

COMMENT ON INDEX public.nowv_cart_items_listed_product_unique_idx IS
    'One listed-price line per product per cart; negotiated lines are separate.';

COMMIT;
