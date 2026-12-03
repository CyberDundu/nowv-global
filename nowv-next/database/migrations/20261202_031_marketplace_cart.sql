BEGIN;

CREATE TABLE public.nowv_carts (
    cart_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    buyer_id TEXT NOT NULL
        REFERENCES public.nowv_users(nowv_id)
        ON DELETE CASCADE,

    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'converted', 'abandoned')),

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX nowv_carts_one_active_per_buyer_idx
    ON public.nowv_carts (buyer_id)
    WHERE status = 'active';

CREATE INDEX nowv_carts_buyer_status_idx
    ON public.nowv_carts (buyer_id, status);

CREATE TABLE public.nowv_cart_items (
    cart_item_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    cart_id UUID NOT NULL
        REFERENCES public.nowv_carts(cart_id)
        ON DELETE CASCADE,

    product_id UUID NOT NULL
        REFERENCES public.nowv_marketplace_products(product_id)
        ON DELETE CASCADE,

    quantity INTEGER NOT NULL
        CHECK (quantity BETWEEN 1 AND 10000),

    pricing_mode TEXT NOT NULL DEFAULT 'listed'
        CHECK (pricing_mode IN ('listed', 'negotiated')),

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_cart_items_product_unique
        UNIQUE (cart_id, product_id)
);

CREATE INDEX nowv_cart_items_cart_created_idx
    ON public.nowv_cart_items (cart_id, created_at);

CREATE INDEX nowv_cart_items_product_idx
    ON public.nowv_cart_items (product_id);

ALTER TABLE public.nowv_carts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.nowv_cart_items ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.nowv_carts
    FROM PUBLIC, anon, authenticated;

REVOKE ALL ON TABLE public.nowv_cart_items
    FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE
    ON TABLE public.nowv_carts
    TO service_role;

GRANT SELECT, INSERT, UPDATE, DELETE
    ON TABLE public.nowv_cart_items
    TO service_role;

COMMENT ON TABLE public.nowv_carts IS
    'Persistent buyer carts. Active carts do not reserve or decrement product stock.';

COMMENT ON TABLE public.nowv_cart_items IS
    'Cart lines reference current marketplace products. Financial terms are snapshotted later when an order is created.';

COMMENT ON COLUMN public.nowv_cart_items.pricing_mode IS
    'listed is used in the initial cart release; negotiated is reserved for accepted structured offers.';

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

    -- Lock the active listing while validating current stock.
    -- This is a short write-time check, not a stock reservation.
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

    -- The partial unique index guarantees one active cart per buyer.
    INSERT INTO public.nowv_carts (buyer_id, status)
    VALUES (p_buyer_id, 'active')
    ON CONFLICT (buyer_id) WHERE status = 'active'
    DO UPDATE SET updated_at = now()
    RETURNING cart_id INTO v_cart_id;

    -- PUT semantics: set the absolute quantity, never increment on retry.
    INSERT INTO public.nowv_cart_items (
        cart_id, product_id, quantity, pricing_mode
    )
    VALUES (
        v_cart_id, p_product_id, p_quantity, 'listed'
    )
    ON CONFLICT (cart_id, product_id)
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

COMMIT;
