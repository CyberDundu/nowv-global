BEGIN;

-- A confirmation represents one buyer action and may create multiple
-- seller/currency orders. The idempotency key is scoped to the buyer.
-- Buyer/cart identifiers intentionally have no cascading foreign keys:
-- these are historical records, not live cart ownership records.
CREATE TABLE public.nowv_marketplace_order_confirmations (
    confirmation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    buyer_id TEXT NOT NULL,
    cart_id UUID NOT NULL,
    idempotency_key UUID NOT NULL,

    buyer_snapshot JSONB NOT NULL
        CHECK (jsonb_typeof(buyer_snapshot) = 'object'),

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_marketplace_order_confirmations_idempotency_unique
        UNIQUE (buyer_id, idempotency_key)
);

CREATE INDEX nowv_marketplace_order_confirmations_buyer_created_idx
    ON public.nowv_marketplace_order_confirmations
        (buyer_id, created_at DESC);


-- One order per seller and currency within a buyer confirmation.
-- "confirmed" means buyer-confirmed; it does not imply seller acceptance,
-- shipping confirmation, payment, or fulfilment.
CREATE TABLE public.nowv_marketplace_orders (
    order_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    confirmation_id UUID NOT NULL
        REFERENCES public.nowv_marketplace_order_confirmations(confirmation_id)
        ON DELETE RESTRICT,

    buyer_id TEXT NOT NULL,
    seller_id TEXT NOT NULL,

    currency TEXT NOT NULL
        CHECK (currency ~ '^[A-Z]{3}$'),

    status TEXT NOT NULL DEFAULT 'confirmed'
        CHECK (status IN ('confirmed')),

    subtotal NUMERIC(30, 6) NOT NULL
        CHECK (subtotal > 0),

    item_count BIGINT NOT NULL
        CHECK (item_count >= 1),

    seller_snapshot JSONB NOT NULL
        CHECK (jsonb_typeof(seller_snapshot) = 'object'),

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_marketplace_orders_confirmation_seller_currency_unique
        UNIQUE (confirmation_id, seller_id, currency),

    CONSTRAINT nowv_marketplace_orders_id_currency_unique
        UNIQUE (order_id, currency)
);

CREATE INDEX nowv_marketplace_orders_buyer_created_idx
    ON public.nowv_marketplace_orders (buyer_id, created_at DESC);

CREATE INDEX nowv_marketplace_orders_seller_created_idx
    ON public.nowv_marketplace_orders (seller_id, created_at DESC);

CREATE INDEX nowv_marketplace_orders_confirmation_idx
    ON public.nowv_marketplace_orders (confirmation_id);


-- Order items contain their own historical snapshots. Product, cart-line and
-- offer IDs are informational references, deliberately not foreign keys.
-- Deleting a live product or cart must not rewrite an existing order.
CREATE TABLE public.nowv_marketplace_order_items (
    order_item_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    order_id UUID NOT NULL,
    cart_item_id UUID NOT NULL,
    product_id UUID NOT NULL,
    marketplace_offer_id UUID,

    pricing_mode TEXT NOT NULL
        CHECK (pricing_mode IN ('listed', 'negotiated')),

    product_name TEXT NOT NULL,
    product_description TEXT,
    product_snapshot JSONB NOT NULL
        CHECK (jsonb_typeof(product_snapshot) = 'object'),

    offer_snapshot JSONB
        CHECK (
            offer_snapshot IS NULL
            OR jsonb_typeof(offer_snapshot) = 'object'
        ),

    quantity INTEGER NOT NULL
        CHECK (quantity BETWEEN 1 AND 10000),

    unit_price NUMERIC(20, 6) NOT NULL
        CHECK (unit_price > 0),

    currency TEXT NOT NULL
        CHECK (currency ~ '^[A-Z]{3}$'),

    line_total NUMERIC(30, 6) NOT NULL
        CHECK (line_total > 0),

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_marketplace_order_items_order_currency_fk
        FOREIGN KEY (order_id, currency)
        REFERENCES public.nowv_marketplace_orders(order_id, currency)
        ON DELETE RESTRICT,

    CONSTRAINT nowv_marketplace_order_items_cart_line_unique
        UNIQUE (cart_item_id),

    CONSTRAINT nowv_marketplace_order_items_offer_consistent
        CHECK (
            (
                pricing_mode = 'listed'
                AND marketplace_offer_id IS NULL
                AND offer_snapshot IS NULL
            )
            OR (
                pricing_mode = 'negotiated'
                AND marketplace_offer_id IS NOT NULL
                AND offer_snapshot IS NOT NULL
            )
        ),

    CONSTRAINT nowv_marketplace_order_items_total_consistent
        CHECK (line_total = unit_price * quantity)
);

CREATE UNIQUE INDEX nowv_marketplace_order_items_offer_unique_idx
    ON public.nowv_marketplace_order_items (marketplace_offer_id)
    WHERE marketplace_offer_id IS NOT NULL;

CREATE INDEX nowv_marketplace_order_items_order_created_idx
    ON public.nowv_marketplace_order_items
        (order_id, created_at, order_item_id);


ALTER TABLE public.nowv_marketplace_order_confirmations
    ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.nowv_marketplace_orders
    ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.nowv_marketplace_order_items
    ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE
    public.nowv_marketplace_order_confirmations,
    public.nowv_marketplace_orders,
    public.nowv_marketplace_order_items
FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT ON TABLE
    public.nowv_marketplace_order_confirmations,
    public.nowv_marketplace_orders,
    public.nowv_marketplace_order_items
TO service_role;


COMMENT ON TABLE public.nowv_marketplace_order_confirmations IS
    'Idempotent buyer confirmation grouping all resulting seller/currency orders.';

COMMENT ON TABLE public.nowv_marketplace_orders IS
    'Buyer-confirmed order, split by seller and currency. Shipping and payment are separate later steps.';

COMMENT ON TABLE public.nowv_marketplace_order_items IS
    'Immutable historical product and commercial snapshots for confirmed orders.';

COMMENT ON COLUMN public.nowv_marketplace_order_items.product_id IS
    'Historical product identifier only; deliberately has no product foreign key.';

COMMENT ON COLUMN public.nowv_marketplace_order_items.marketplace_offer_id IS
    'Historical accepted-offer identifier; deliberately has no offer foreign key.';


-- Reusable response for both the first confirmation and idempotent retries.
CREATE OR REPLACE FUNCTION public.nowv_marketplace_order_confirmation_result(
    p_confirmation_id UUID
)
RETURNS JSONB
LANGUAGE SQL
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
    SELECT jsonb_build_object(
        'confirmation_id', confirmation.confirmation_id,
        'idempotency_key', confirmation.idempotency_key,
        'created_at', confirmation.created_at,
        'orders',
        COALESCE(
            (
                SELECT jsonb_agg(
                    jsonb_build_object(
                        'order_id', order_row.order_id,
                        'buyer_id', order_row.buyer_id,
                        'seller_id', order_row.seller_id,
                        'currency', order_row.currency,
                        'status', order_row.status,
                        'subtotal', order_row.subtotal::TEXT,
                        'item_count', order_row.item_count,
                        'seller', order_row.seller_snapshot,
                        'created_at', order_row.created_at,
                        'items',
                        COALESCE(
                            (
                                SELECT jsonb_agg(
                                    jsonb_build_object(
                                        'order_item_id', item.order_item_id,
                                        'cart_item_id', item.cart_item_id,
                                        'product_id', item.product_id,
                                        'marketplace_offer_id',
                                            item.marketplace_offer_id,
                                        'pricing_mode', item.pricing_mode,
                                        'product_name', item.product_name,
                                        'product_description',
                                            item.product_description,
                                        'product_snapshot',
                                            item.product_snapshot,
                                        'offer_snapshot', item.offer_snapshot,
                                        'quantity', item.quantity,
                                        'unit_price', item.unit_price::TEXT,
                                        'currency', item.currency,
                                        'line_total', item.line_total::TEXT,
                                        'created_at', item.created_at
                                    )
                                    ORDER BY item.created_at, item.order_item_id
                                )
                                FROM public.nowv_marketplace_order_items AS item
                                WHERE item.order_id = order_row.order_id
                            ),
                            '[]'::JSONB
                        )
                    )
                    ORDER BY order_row.seller_id, order_row.currency
                )
                FROM public.nowv_marketplace_orders AS order_row
                WHERE order_row.confirmation_id =
                    confirmation.confirmation_id
            ),
            '[]'::JSONB
        )
    )
    FROM public.nowv_marketplace_order_confirmations AS confirmation
    WHERE confirmation.confirmation_id = p_confirmation_id;
$$;


-- Confirm the entire active cart atomically. A successful confirmation
-- converts the cart; its lines are retained as historical audit records.
-- No inventory is reserved or decremented by this function.
CREATE OR REPLACE FUNCTION public.nowv_confirm_marketplace_cart(
    p_buyer_id TEXT,
    p_idempotency_key UUID
)
RETURNS JSONB
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_existing_confirmation_id UUID;
    v_confirmation_id UUID;
    v_cart_id UUID;

    v_buyer_snapshot JSONB;
    v_seller_snapshot JSONB;

    v_cart_line RECORD;
    v_product public.nowv_marketplace_products%ROWTYPE;
    v_offer public.nowv_marketplace_offers%ROWTYPE;

    v_checked_product_id UUID;
    v_cart_product_quantity NUMERIC;

    v_unit_price NUMERIC(20, 6);
    v_currency TEXT;
    v_line_total NUMERIC(30, 6);

    v_product_snapshot JSONB;
    v_offer_snapshot JSONB;
    v_lines JSONB := '[]'::JSONB;

    v_group RECORD;
    v_group_line JSONB;
    v_group_subtotal NUMERIC(30, 6);
    v_group_item_count BIGINT;
    v_order_id UUID;

    v_updated_rows BIGINT;
BEGIN
    IF p_buyer_id IS NULL
       OR btrim(p_buyer_id) = ''
       OR p_idempotency_key IS NULL
    THEN
        RAISE EXCEPTION 'Invalid order confirmation request.'
            USING ERRCODE = '22023';
    END IF;

    -- Serialize retries using the same buyer/key. A hash collision can only
    -- cause harmless extra serialization; the unique key remains authoritative.
    PERFORM pg_advisory_xact_lock(
        hashtextextended(
            p_buyer_id || ':' || p_idempotency_key::TEXT,
            0
        )
    );

    SELECT confirmation.confirmation_id
    INTO v_existing_confirmation_id
    FROM public.nowv_marketplace_order_confirmations AS confirmation
    WHERE confirmation.buyer_id = p_buyer_id
      AND confirmation.idempotency_key = p_idempotency_key;

    IF FOUND THEN
        RETURN public.nowv_marketplace_order_confirmation_result(
            v_existing_confirmation_id
        );
    END IF;

    -- Lock the active cart so a concurrent confirmation or cart mutation
    -- cannot produce a partial or duplicated checkout.
    SELECT cart.cart_id
    INTO v_cart_id
    FROM public.nowv_carts AS cart
    WHERE cart.buyer_id = p_buyer_id
      AND cart.status = 'active'
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'No active cart is available for confirmation.'
            USING ERRCODE = 'P0002';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_cart_items AS item
        WHERE item.cart_id = v_cart_id
    ) THEN
        RAISE EXCEPTION 'The cart is empty.'
            USING ERRCODE = 'P0004';
    END IF;

    SELECT jsonb_build_object(
        'user_id', account.nowv_id,
        'username', account.username,
        'display_name', account.display_name
    )
    INTO v_buyer_snapshot
    FROM public.nowv_users AS account
    WHERE account.nowv_id = p_buyer_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Buyer account not found.'
            USING ERRCODE = 'P0002';
    END IF;

    -- Cart lines are locked and processed in product order. All lines for
    -- the same product are counted together for the final availability check.
    FOR v_cart_line IN
        SELECT item.*
        FROM public.nowv_cart_items AS item
        WHERE item.cart_id = v_cart_id
        ORDER BY item.product_id, item.cart_item_id
        FOR UPDATE
    LOOP
        IF v_checked_product_id IS DISTINCT FROM v_cart_line.product_id THEN
            SELECT product.*
            INTO v_product
            FROM public.nowv_marketplace_products AS product
            WHERE product.product_id = v_cart_line.product_id
            FOR SHARE;

            IF NOT FOUND OR v_product.status <> 'active' THEN
                RAISE EXCEPTION
                    'A cart product is no longer available.'
                    USING ERRCODE = 'P0002';
            END IF;

            IF v_product.availability_status = 'out_of_stock' THEN
                RAISE EXCEPTION
                    'A cart product is out of stock.'
                    USING ERRCODE = 'P0001';
            END IF;

            SELECT COALESCE(SUM(item.quantity), 0)
            INTO v_cart_product_quantity
            FROM public.nowv_cart_items AS item
            WHERE item.cart_id = v_cart_id
              AND item.product_id = v_cart_line.product_id;

            IF v_product.availability_status = 'in_stock'
               AND v_cart_product_quantity > v_product.available_quantity
            THEN
                RAISE EXCEPTION
                    'Combined cart quantity exceeds available stock.'
                    USING ERRCODE = 'P0003';
            END IF;

            v_checked_product_id := v_cart_line.product_id;
        END IF;

        v_offer_snapshot := NULL;

        IF v_cart_line.pricing_mode = 'listed' THEN
            IF v_cart_line.marketplace_offer_id IS NOT NULL THEN
                RAISE EXCEPTION 'Listed cart line has an offer reference.'
                    USING ERRCODE = 'P0004';
            END IF;

            v_unit_price := v_product.price;
            v_currency := v_product.currency;

        ELSIF v_cart_line.pricing_mode = 'negotiated' THEN
            IF v_cart_line.marketplace_offer_id IS NULL THEN
                RAISE EXCEPTION 'Negotiated cart line has no accepted offer.'
                    USING ERRCODE = 'P0004';
            END IF;

            SELECT offer.*
            INTO v_offer
            FROM public.nowv_marketplace_offers AS offer
            JOIN public.nowv_marketplace_negotiations AS negotiation
              ON negotiation.negotiation_id = offer.negotiation_id
            WHERE offer.offer_id = v_cart_line.marketplace_offer_id
              AND offer.status = 'accepted'
              AND offer.quantity = v_cart_line.quantity
              AND negotiation.status = 'agreed'
              AND negotiation.buyer_id = p_buyer_id
              AND negotiation.seller_id = v_product.seller_id
              AND negotiation.product_id = v_product.product_id
            FOR SHARE OF offer, negotiation;

            IF NOT FOUND THEN
                RAISE EXCEPTION
                    'Accepted negotiated terms are no longer valid.'
                    USING ERRCODE = 'P0004';
            END IF;

            v_unit_price := v_offer.unit_price;
            v_currency := v_offer.currency;

            v_offer_snapshot := jsonb_build_object(
                'offer_id', v_offer.offer_id,
                'quantity', v_offer.quantity,
                'unit_price', v_offer.unit_price::TEXT,
                'currency', v_offer.currency,
                'note', v_offer.note,
                'created_at', v_offer.created_at,
                'accepted_at', v_offer.responded_at
            );

        ELSE
            RAISE EXCEPTION 'Unknown cart pricing mode.'
                USING ERRCODE = 'P0004';
        END IF;

        v_line_total := v_unit_price * v_cart_line.quantity;

        v_product_snapshot := jsonb_build_object(
            'product_id', v_product.product_id,
            'seller_id', v_product.seller_id,
            'name', v_product.name,
            'description', v_product.description,
            'listed_price', v_product.price::TEXT,
            'listed_currency', v_product.currency
        );

        v_lines := v_lines || jsonb_build_array(
            jsonb_build_object(
                'cart_item_id', v_cart_line.cart_item_id,
                'product_id', v_product.product_id,
                'seller_id', v_product.seller_id,
                'pricing_mode', v_cart_line.pricing_mode,
                'marketplace_offer_id',
                    v_cart_line.marketplace_offer_id,
                'quantity', v_cart_line.quantity,
                'unit_price', v_unit_price::TEXT,
                'currency', v_currency,
                'line_total', v_line_total::TEXT,
                'product_name', v_product.name,
                'product_description', v_product.description,
                'product_snapshot', v_product_snapshot,
                'offer_snapshot', v_offer_snapshot
            )
        );
    END LOOP;

    -- This row and all resulting orders are committed or rolled back together.
    INSERT INTO public.nowv_marketplace_order_confirmations (
        buyer_id,
        cart_id,
        idempotency_key,
        buyer_snapshot
    )
    VALUES (
        p_buyer_id,
        v_cart_id,
        p_idempotency_key,
        v_buyer_snapshot
    )
    RETURNING confirmation_id INTO v_confirmation_id;

    -- One order per seller/currency, without merging individual cart lines.
    FOR v_group IN
        SELECT
            entries.line ->> 'seller_id' AS seller_id,
            entries.line ->> 'currency' AS currency
        FROM jsonb_array_elements(v_lines) AS entries(line)
        GROUP BY
            entries.line ->> 'seller_id',
            entries.line ->> 'currency'
        ORDER BY 1, 2
    LOOP
        SELECT jsonb_build_object(
            'user_id', seller_application.user_id,
            'username', seller_account.username,
            'display_name', seller_account.display_name,
            'shop_name', seller_application.shop_name,
            'shop_description', seller_application.shop_description,
            'country', seller_application.country,
            'city', seller_application.city
        )
        INTO v_seller_snapshot
        FROM public.nowv_marketplace_seller_applications
            AS seller_application
        JOIN public.nowv_users AS seller_account
          ON seller_account.nowv_id = seller_application.user_id
        WHERE seller_application.user_id = v_group.seller_id
          AND seller_application.status = 'approved'
        FOR SHARE OF seller_application, seller_account;

        IF NOT FOUND THEN
            RAISE EXCEPTION
                'A seller is no longer verified for marketplace orders.'
                USING ERRCODE = 'P0002';
        END IF;

        SELECT
            COUNT(*),
            SUM((entries.line ->> 'line_total')::NUMERIC)
        INTO
            v_group_item_count,
            v_group_subtotal
        FROM jsonb_array_elements(v_lines) AS entries(line)
        WHERE entries.line ->> 'seller_id' = v_group.seller_id
          AND entries.line ->> 'currency' = v_group.currency;

        INSERT INTO public.nowv_marketplace_orders (
            confirmation_id,
            buyer_id,
            seller_id,
            currency,
            status,
            subtotal,
            item_count,
            seller_snapshot
        )
        VALUES (
            v_confirmation_id,
            p_buyer_id,
            v_group.seller_id,
            v_group.currency,
            'confirmed',
            v_group_subtotal,
            v_group_item_count,
            v_seller_snapshot
        )
        RETURNING order_id INTO v_order_id;

        FOR v_group_line IN
            SELECT entries.line
            FROM jsonb_array_elements(v_lines) AS entries(line)
            WHERE entries.line ->> 'seller_id' = v_group.seller_id
              AND entries.line ->> 'currency' = v_group.currency
            ORDER BY entries.line ->> 'cart_item_id'
        LOOP
            INSERT INTO public.nowv_marketplace_order_items (
                order_id,
                cart_item_id,
                product_id,
                marketplace_offer_id,
                pricing_mode,
                product_name,
                product_description,
                product_snapshot,
                offer_snapshot,
                quantity,
                unit_price,
                currency,
                line_total
            )
            VALUES (
                v_order_id,
                (v_group_line ->> 'cart_item_id')::UUID,
                (v_group_line ->> 'product_id')::UUID,
                (v_group_line ->> 'marketplace_offer_id')::UUID,
                v_group_line ->> 'pricing_mode',
                v_group_line ->> 'product_name',
                v_group_line ->> 'product_description',
                v_group_line -> 'product_snapshot',
                CASE
                    WHEN v_group_line -> 'offer_snapshot' = 'null'::JSONB
                    THEN NULL
                    ELSE v_group_line -> 'offer_snapshot'
                END,
                (v_group_line ->> 'quantity')::INTEGER,
                (v_group_line ->> 'unit_price')::NUMERIC,
                v_group_line ->> 'currency',
                (v_group_line ->> 'line_total')::NUMERIC
            );
        END LOOP;
    END LOOP;

    -- Converted carts disappear from the active-cart API. Keeping their
    -- lines preserves the historical link and prevents offer reuse.
    UPDATE public.nowv_carts
    SET status = 'converted',
        updated_at = clock_timestamp()
    WHERE cart_id = v_cart_id
      AND buyer_id = p_buyer_id
      AND status = 'active';

    GET DIAGNOSTICS v_updated_rows = ROW_COUNT;

    IF v_updated_rows <> 1 THEN
        RAISE EXCEPTION 'Cart conversion failed.'
            USING ERRCODE = 'P0001';
    END IF;

    RETURN public.nowv_marketplace_order_confirmation_result(
        v_confirmation_id
    );
END;
$$;


REVOKE ALL ON FUNCTION
    public.nowv_marketplace_order_confirmation_result(UUID)
FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION
    public.nowv_marketplace_order_confirmation_result(UUID)
TO service_role;

REVOKE ALL ON FUNCTION
    public.nowv_confirm_marketplace_cart(TEXT, UUID)
FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION
    public.nowv_confirm_marketplace_cart(TEXT, UUID)
TO service_role;


COMMIT;
