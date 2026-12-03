BEGIN;

CREATE OR REPLACE FUNCTION public.nowv_set_marketplace_cart_line_quantity(
    p_buyer_id TEXT,
    p_cart_item_id UUID,
    p_quantity INTEGER
)
RETURNS UUID
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_cart_id UUID;
    v_product_id UUID;
    v_pricing_mode TEXT;
    v_availability TEXT;
    v_available_quantity INTEGER;
BEGIN
    IF p_buyer_id IS NULL OR btrim(p_buyer_id) = ''
       OR p_cart_item_id IS NULL
    THEN
        RAISE EXCEPTION 'Invalid cart line request.'
            USING ERRCODE = '22023';
    END IF;

    IF p_quantity IS NULL OR p_quantity < 1 OR p_quantity > 10000 THEN
        RAISE EXCEPTION 'Cart quantity must be between 1 and 10000.'
            USING ERRCODE = '22023';
    END IF;

    SELECT c.cart_id, ci.product_id, ci.pricing_mode
    INTO v_cart_id, v_product_id, v_pricing_mode
    FROM public.nowv_carts AS c
    JOIN public.nowv_cart_items AS ci
      ON ci.cart_id = c.cart_id
    WHERE c.buyer_id = p_buyer_id
      AND c.status = 'active'
      AND ci.cart_item_id = p_cart_item_id
    FOR UPDATE OF c, ci;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Cart line not found.'
            USING ERRCODE = 'P0002';
    END IF;

    IF v_pricing_mode <> 'listed' THEN
        RAISE EXCEPTION 'Accepted negotiated cart terms cannot be changed.'
            USING ERRCODE = 'P0004';
    END IF;

    SELECT p.availability_status, p.available_quantity
    INTO v_availability, v_available_quantity
    FROM public.nowv_marketplace_products AS p
    WHERE p.product_id = v_product_id
      AND p.status = 'active'
    FOR SHARE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Product not found or is no longer active.'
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

    UPDATE public.nowv_cart_items
    SET quantity = p_quantity,
        updated_at = now()
    WHERE cart_item_id = p_cart_item_id
      AND cart_id = v_cart_id;

    UPDATE public.nowv_carts
    SET updated_at = now()
    WHERE cart_id = v_cart_id;

    RETURN p_cart_item_id;
END;
$$;

REVOKE ALL ON FUNCTION public.nowv_set_marketplace_cart_line_quantity(
    TEXT, UUID, INTEGER
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.nowv_set_marketplace_cart_line_quantity(
    TEXT, UUID, INTEGER
) TO service_role;

COMMIT;
