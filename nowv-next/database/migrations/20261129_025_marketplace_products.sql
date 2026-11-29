BEGIN;

CREATE TABLE public.nowv_marketplace_products (
    product_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    seller_id TEXT NOT NULL
        REFERENCES public.nowv_marketplace_seller_applications(user_id)
        ON DELETE CASCADE,

    name TEXT NOT NULL
        CHECK (length(trim(name)) BETWEEN 1 AND 160),

    description TEXT
        CHECK (description IS NULL OR length(description) <= 4000),

    price NUMERIC(20, 6) NOT NULL
        CHECK (price > 0),

    currency TEXT NOT NULL
        CHECK (currency ~ '^[A-Z]{3}$'),

    available_quantity INTEGER NOT NULL DEFAULT 0
        CHECK (available_quantity >= 0),

    availability_status TEXT NOT NULL DEFAULT 'out_of_stock'
        CHECK (
            availability_status IN (
                'in_stock',
                'made_to_order',
                'out_of_stock'
            )
        ),

    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'active', 'archived')),

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_marketplace_product_availability_consistent
        CHECK (
            (
                availability_status = 'in_stock'
                AND available_quantity > 0
            )
            OR (
                availability_status = 'out_of_stock'
                AND available_quantity = 0
            )
            OR availability_status = 'made_to_order'
        )
);

CREATE INDEX nowv_marketplace_products_status_created_idx
    ON public.nowv_marketplace_products (status, created_at DESC);

CREATE INDEX nowv_marketplace_products_seller_status_created_idx
    ON public.nowv_marketplace_products (
        seller_id,
        status,
        created_at DESC
    );

CREATE TABLE public.nowv_marketplace_product_images (
    image_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    product_id UUID NOT NULL
        REFERENCES public.nowv_marketplace_products(product_id)
        ON DELETE CASCADE,

    storage_path TEXT NOT NULL UNIQUE,

    mime_type TEXT NOT NULL
        CHECK (mime_type IN ('image/jpeg', 'image/png', 'image/webp')),

    size_bytes INTEGER NOT NULL
        CHECK (size_bytes BETWEEN 1 AND 5242880),

    display_order SMALLINT NOT NULL
        CHECK (display_order BETWEEN 0 AND 7),

    alt_text TEXT
        CHECK (alt_text IS NULL OR length(alt_text) <= 250),

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_marketplace_product_image_path_valid
        CHECK (
            storage_path =
                product_id::TEXT || '/' || image_id::TEXT ||
                CASE mime_type
                    WHEN 'image/jpeg' THEN '.jpg'
                    WHEN 'image/png' THEN '.png'
                    WHEN 'image/webp' THEN '.webp'
                END
        ),

    CONSTRAINT nowv_marketplace_product_image_order_unique
        UNIQUE (product_id, display_order)
);

CREATE INDEX nowv_marketplace_product_images_product_order_idx
    ON public.nowv_marketplace_product_images (
        product_id,
        display_order
    );


-- Only approved sellers may own or modify product listings.
CREATE OR REPLACE FUNCTION public.nowv_marketplace_require_approved_seller()
RETURNS TRIGGER
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.seller_id <> OLD.seller_id THEN
        RAISE EXCEPTION 'Product ownership cannot be transferred.'
            USING ERRCODE = '23514';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.nowv_marketplace_seller_applications AS application
        WHERE application.user_id = NEW.seller_id
          AND application.status = 'approved'
    )
    THEN
        RAISE EXCEPTION 'Only verified sellers may manage products.'
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER nowv_marketplace_product_requires_approved_seller
    BEFORE INSERT OR UPDATE
    ON public.nowv_marketplace_products
    FOR EACH ROW
    EXECUTE FUNCTION public.nowv_marketplace_require_approved_seller();


-- Serialize image changes against the parent product. Image identity and
-- storage location are immutable; only ordering and alt text may be edited.
CREATE OR REPLACE FUNCTION public.nowv_marketplace_lock_product_image_parent()
RETURNS TRIGGER
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_product_id UUID;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.product_id <> OLD.product_id
           OR NEW.image_id <> OLD.image_id
           OR NEW.storage_path <> OLD.storage_path
           OR NEW.mime_type <> OLD.mime_type
           OR NEW.size_bytes <> OLD.size_bytes
        THEN
            RAISE EXCEPTION 'Product image identity is immutable.'
                USING ERRCODE = '23514';
        END IF;

        v_product_id := OLD.product_id;
    ELSIF TG_OP = 'DELETE' THEN
        v_product_id := OLD.product_id;
    ELSE
        v_product_id := NEW.product_id;
    END IF;

    PERFORM 1
    FROM public.nowv_marketplace_products AS product
    WHERE product.product_id = v_product_id
    FOR UPDATE;

    IF NOT FOUND AND TG_OP <> 'DELETE' THEN
        RAISE EXCEPTION 'Product not found.'
            USING ERRCODE = '23503';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER nowv_marketplace_image_lock_parent
    BEFORE INSERT OR UPDATE OR DELETE
    ON public.nowv_marketplace_product_images
    FOR EACH ROW
    EXECUTE FUNCTION public.nowv_marketplace_lock_product_image_parent();

REVOKE ALL ON FUNCTION
    public.nowv_marketplace_lock_product_image_parent()
    FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION
    public.nowv_marketplace_lock_product_image_parent()
    TO service_role;

-- Check the image invariant at transaction end. This allows a draft product
-- and its first image to be created in one transaction before publication.
CREATE OR REPLACE FUNCTION public.nowv_marketplace_assert_product_has_image(
    p_product_id UUID
)
RETURNS VOID
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_status TEXT;
BEGIN
    -- Serialize image changes for this product before checking the invariant.
    SELECT product.status
    INTO v_status
    FROM public.nowv_marketplace_products AS product
    WHERE product.product_id = p_product_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN;
    END IF;

    IF v_status = 'active'
       AND NOT EXISTS (
        SELECT 1
        FROM public.nowv_marketplace_product_images AS image
        WHERE image.product_id = p_product_id
    )
    THEN
        RAISE EXCEPTION
            'An active marketplace product must have at least one image.'
            USING ERRCODE = '23514';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION public.nowv_marketplace_check_product_image()
RETURNS TRIGGER
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF TG_TABLE_NAME = 'nowv_marketplace_products' THEN
        PERFORM public.nowv_marketplace_assert_product_has_image(
            NEW.product_id
        );
    ELSE
        IF TG_OP <> 'INSERT' THEN
            PERFORM public.nowv_marketplace_assert_product_has_image(
                OLD.product_id
            );
        END IF;

        IF TG_OP <> 'DELETE' THEN
            PERFORM public.nowv_marketplace_assert_product_has_image(
                NEW.product_id
            );
        END IF;
    END IF;

    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER nowv_marketplace_product_requires_image
    AFTER INSERT OR UPDATE
    ON public.nowv_marketplace_products
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    EXECUTE FUNCTION public.nowv_marketplace_check_product_image();

CREATE CONSTRAINT TRIGGER nowv_marketplace_image_preserves_active_product
    AFTER INSERT OR UPDATE OR DELETE
    ON public.nowv_marketplace_product_images
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    EXECUTE FUNCTION public.nowv_marketplace_check_product_image();

REVOKE ALL ON FUNCTION
    public.nowv_marketplace_require_approved_seller()
    FROM PUBLIC, anon, authenticated;

REVOKE ALL ON FUNCTION
    public.nowv_marketplace_assert_product_has_image(UUID)
    FROM PUBLIC, anon, authenticated;

REVOKE ALL ON FUNCTION
    public.nowv_marketplace_check_product_image()
    FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION
    public.nowv_marketplace_require_approved_seller()
    TO service_role;

GRANT EXECUTE ON FUNCTION
    public.nowv_marketplace_assert_product_has_image(UUID)
    TO service_role;

GRANT EXECUTE ON FUNCTION
    public.nowv_marketplace_check_product_image()
    TO service_role;

ALTER TABLE public.nowv_marketplace_products
    ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.nowv_marketplace_product_images
    ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.nowv_marketplace_products
    FROM PUBLIC, anon, authenticated;

REVOKE ALL ON TABLE public.nowv_marketplace_product_images
    FROM PUBLIC, anon, authenticated;

GRANT ALL ON TABLE public.nowv_marketplace_products
    TO service_role;

GRANT ALL ON TABLE public.nowv_marketplace_product_images
    TO service_role;

-- Create a private product-image bucket when Supabase Storage is installed.
DO $$
BEGIN
    IF to_regclass('storage.buckets') IS NOT NULL THEN
        EXECUTE $bucket$
            INSERT INTO storage.buckets (
                id,
                name,
                public,
                file_size_limit,
                allowed_mime_types
            )
            VALUES (
                'nowv-product-images',
                'nowv-product-images',
                FALSE,
                5242880,
                ARRAY[
                    'image/jpeg',
                    'image/png',
                    'image/webp'
                ]::TEXT[]
            )
            ON CONFLICT (id)
            DO UPDATE SET
                public = FALSE,
                file_size_limit = 5242880,
                allowed_mime_types = EXCLUDED.allowed_mime_types
        $bucket$;
    END IF;
END;
$$;

COMMENT ON TABLE public.nowv_marketplace_products IS
    'Product listings owned by verified NowV marketplace sellers.';

COMMENT ON TABLE public.nowv_marketplace_product_images IS
    'Private product-image metadata; object access is mediated by the backend.';

COMMENT ON COLUMN public.nowv_marketplace_products.status IS
    'draft: unpublished; active: visible in catalogue; archived: withdrawn.';

COMMENT ON COLUMN public.nowv_marketplace_products.price IS
    'Positive unit price expressed in the three-letter currency code.';

COMMIT;
