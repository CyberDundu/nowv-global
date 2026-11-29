BEGIN;

CREATE TABLE public.nowv_marketplace_seller_applications (
    user_id TEXT PRIMARY KEY
        REFERENCES public.nowv_users(nowv_id)
        ON DELETE CASCADE,

    seller_type TEXT NOT NULL
        CHECK (seller_type IN ('individual', 'company')),

    shop_name TEXT NOT NULL
        CHECK (length(trim(shop_name)) BETWEEN 1 AND 120),

    shop_description TEXT
        CHECK (
            shop_description IS NULL
            OR length(shop_description) <= 2000
        ),

    legal_name TEXT NOT NULL
        CHECK (length(trim(legal_name)) BETWEEN 1 AND 200),

    company_registration_number TEXT
        CHECK (
            company_registration_number IS NULL
            OR length(trim(company_registration_number)) <= 120
        ),

    country TEXT NOT NULL
        CHECK (length(trim(country)) BETWEEN 1 AND 100),

    city TEXT
        CHECK (city IS NULL OR length(city) <= 120),

    business_address TEXT
        CHECK (business_address IS NULL OR length(business_address) <= 500),

    contact_email TEXT
        CHECK (contact_email IS NULL OR length(contact_email) <= 254),

    contact_phone TEXT
        CHECK (contact_phone IS NULL OR length(contact_phone) <= 40),

    website_url TEXT
        CHECK (website_url IS NULL OR length(website_url) <= 500),

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected')),

    reviewer_notes TEXT
        CHECK (reviewer_notes IS NULL OR length(reviewer_notes) <= 4000),

    rejection_reason TEXT
        CHECK (rejection_reason IS NULL OR length(rejection_reason) <= 2000),

    reviewed_by TEXT
        REFERENCES public.nowv_users(nowv_id)
        ON DELETE RESTRICT,

    reviewed_at TIMESTAMPTZ,

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT nowv_marketplace_company_registration_required
        CHECK (
            seller_type <> 'company'
            OR (
                company_registration_number IS NOT NULL
                AND length(trim(company_registration_number)) > 0
            )
        ),

    CONSTRAINT nowv_marketplace_review_state_consistent
        CHECK (
            (
                status = 'pending'
                AND reviewed_by IS NULL
                AND reviewed_at IS NULL
            )
            OR
            (
                status IN ('approved', 'rejected')
                AND reviewed_by IS NOT NULL
                AND reviewed_at IS NOT NULL
            )
        ),

    CONSTRAINT nowv_marketplace_rejection_reason_required
        CHECK (
            status <> 'rejected'
            OR (
                rejection_reason IS NOT NULL
                AND length(trim(rejection_reason)) > 0
            )
        )
);

CREATE INDEX nowv_marketplace_seller_applications_status_created_idx
    ON public.nowv_marketplace_seller_applications (status, created_at);

CREATE INDEX nowv_marketplace_seller_applications_reviewed_by_idx
    ON public.nowv_marketplace_seller_applications (reviewed_by)
    WHERE reviewed_by IS NOT NULL;

ALTER TABLE public.nowv_marketplace_seller_applications
    ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.nowv_marketplace_seller_applications
    FROM PUBLIC, anon, authenticated;

GRANT ALL ON TABLE public.nowv_marketplace_seller_applications
    TO service_role;

COMMENT ON TABLE public.nowv_marketplace_seller_applications IS
    'Marketplace seller applications and manual verification decisions. One application/shop per NowV account.';

COMMENT ON COLUMN public.nowv_marketplace_seller_applications.status IS
    'pending: awaiting review; approved: verified seller; rejected: applicant may correct and resubmit.';

COMMENT ON COLUMN public.nowv_marketplace_seller_applications.reviewer_notes IS
    'Private internal notes for authorized marketplace reviewers.';

COMMIT;
