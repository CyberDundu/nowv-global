BEGIN;

CREATE OR REPLACE FUNCTION public.nowv_remove_marketplace_cart_item(
    p_buyer_id TEXT,
    p_cart_item_id UUID
)
RETURNS VOID
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_cart_id UUID;
BEGIN
    IF p_buyer_id IS NULL OR btrim(p_buyer_id) = ''
       OR p_cart_item_id IS NULL
    THEN
        RAISE EXCEPTION 'Invalid cart item removal request.'
            USING ERRCODE = '22023';
    END IF;

    -- Lock the active cart before deleting its line. This serializes
    -- removal against confirmation, which takes the same parent lock.
    SELECT cart.cart_id
    INTO v_cart_id
    FROM public.nowv_carts AS cart
    WHERE cart.buyer_id = p_buyer_id
      AND cart.status = 'active'
      AND EXISTS (
          SELECT 1
          FROM public.nowv_cart_items AS item
          WHERE item.cart_id = cart.cart_id
            AND item.cart_item_id = p_cart_item_id
      )
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN;
    END IF;

    DELETE FROM public.nowv_cart_items
    WHERE cart_id = v_cart_id
      AND cart_item_id = p_cart_item_id;

    UPDATE public.nowv_carts
    SET updated_at = clock_timestamp()
    WHERE cart_id = v_cart_id
      AND status = 'active';
END;
$$;


CREATE OR REPLACE FUNCTION public.nowv_clear_marketplace_cart(
    p_buyer_id TEXT
)
RETURNS VOID
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_cart_id UUID;
BEGIN
    IF p_buyer_id IS NULL OR btrim(p_buyer_id) = '' THEN
        RAISE EXCEPTION 'Invalid cart clearing request.'
            USING ERRCODE = '22023';
    END IF;

    SELECT cart.cart_id
    INTO v_cart_id
    FROM public.nowv_carts AS cart
    WHERE cart.buyer_id = p_buyer_id
      AND cart.status = 'active'
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN;
    END IF;

    DELETE FROM public.nowv_cart_items
    WHERE cart_id = v_cart_id;

    UPDATE public.nowv_carts
    SET updated_at = clock_timestamp()
    WHERE cart_id = v_cart_id
      AND status = 'active';
END;
$$;


REVOKE ALL ON FUNCTION
    public.nowv_remove_marketplace_cart_item(TEXT, UUID)
FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION
    public.nowv_remove_marketplace_cart_item(TEXT, UUID)
TO service_role;


REVOKE ALL ON FUNCTION
    public.nowv_clear_marketplace_cart(TEXT)
FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION
    public.nowv_clear_marketplace_cart(TEXT)
TO service_role;


COMMENT ON FUNCTION
    public.nowv_remove_marketplace_cart_item(TEXT, UUID)
IS 'Removes one line only from an active buyer cart, serialized against order confirmation.';

COMMENT ON FUNCTION
    public.nowv_clear_marketplace_cart(TEXT)
IS 'Clears lines only from an active buyer cart, serialized against order confirmation.';

COMMIT;
