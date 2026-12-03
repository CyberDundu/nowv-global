BEGIN;

CREATE TABLE public.nowv_marketplace_favorites (
    user_id TEXT NOT NULL
        REFERENCES public.nowv_users(nowv_id)
        ON DELETE CASCADE,

    product_id UUID NOT NULL
        REFERENCES public.nowv_marketplace_products(product_id)
        ON DELETE CASCADE,

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_marketplace_favorites_pkey
        PRIMARY KEY (user_id, product_id)
);

CREATE INDEX nowv_marketplace_favorites_user_created_idx
    ON public.nowv_marketplace_favorites (user_id, created_at DESC);

ALTER TABLE public.nowv_marketplace_favorites ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.nowv_marketplace_favorites
    FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, DELETE
    ON TABLE public.nowv_marketplace_favorites
    TO service_role;

COMMENT ON TABLE public.nowv_marketplace_favorites IS
    'Products saved by NowV marketplace users. Saving a product does not reserve stock.';

COMMIT;
