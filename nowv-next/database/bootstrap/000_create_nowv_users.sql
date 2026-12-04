CREATE TABLE public.nowv_users (
    nowv_id TEXT NOT NULL PRIMARY KEY,
    display_name TEXT NOT NULL,
    preferred_lang TEXT NOT NULL DEFAULT 'English',
    pin_code TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    password_hash TEXT
);

ALTER TABLE public.nowv_users ENABLE ROW LEVEL SECURITY;
