-- NowV Messenger
-- Migration 001: Public usernames and independent device sessions.
-- This migration must first be tested against a non-production database.

BEGIN;

-- Preserve existing NowV IDs and password hashes.
ALTER TABLE public.nowv_users
    ADD COLUMN username TEXT,
    ADD COLUMN username_changed_at TIMESTAMPTZ;

-- Usernames are stored in lowercase.
ALTER TABLE public.nowv_users
    ADD CONSTRAINT nowv_users_username_format
    CHECK (
        username IS NULL
        OR username ~ '^[a-z][a-z0-9_]{2,23}$'
    );

-- Existing users may temporarily have NULL usernames.
-- New registrations will require a username in the application.
CREATE UNIQUE INDEX nowv_users_username_unique
    ON public.nowv_users (LOWER(username))
    WHERE username IS NOT NULL;

-- Enforce the username-change cooldown at database level.
CREATE OR REPLACE FUNCTION public.enforce_nowv_username_cooldown()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.username_changed_at := NULL;

        IF NEW.username IS NOT NULL THEN
            NEW.username := LOWER(NEW.username);
            NEW.username_changed_at := NOW();
        END IF;

        RETURN NEW;
    END IF;

    IF OLD.username IS NOT NULL AND NEW.username IS NULL THEN
        RAISE EXCEPTION 'An established username cannot be removed.';
    END IF;

    IF NEW.username IS NOT NULL THEN
        NEW.username := LOWER(NEW.username);
    END IF;

    -- Never allow callers to manipulate the cooldown timestamp.
    NEW.username_changed_at := OLD.username_changed_at;

    IF OLD.username IS DISTINCT FROM NEW.username THEN
        IF OLD.username IS NOT NULL
           AND (
               OLD.username_changed_at IS NULL
               OR OLD.username_changed_at > NOW() - INTERVAL '30 days'
           )
        THEN
            RAISE EXCEPTION 'Username can only be changed once every 30 days.';
        END IF;

        NEW.username_changed_at := NOW();
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER nowv_users_username_cooldown
    BEFORE INSERT OR UPDATE
    ON public.nowv_users
    FOR EACH ROW
    EXECUTE FUNCTION public.enforce_nowv_username_cooldown();

-- Each device/browser receives its own independent session.
-- Only SHA-256 token hashes are stored, never raw session tokens.
CREATE TABLE public.nowv_user_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    user_id TEXT NOT NULL
        REFERENCES public.nowv_users(nowv_id)
        ON DELETE CASCADE,

    token_hash CHAR(64) NOT NULL UNIQUE
        CHECK (token_hash ~ '^[a-f0-9]{64}$'),

    device_name TEXT,
    user_agent TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- Rolling inactivity expiry and fixed absolute expiry.
    expires_at TIMESTAMPTZ NOT NULL,
    absolute_expires_at TIMESTAMPTZ NOT NULL,

    revoked_at TIMESTAMPTZ,

    CONSTRAINT nowv_session_expiry_order
        CHECK (expires_at <= absolute_expires_at),

    CONSTRAINT nowv_session_inactivity_expiry
        CHECK (expires_at > created_at),

    CONSTRAINT nowv_session_absolute_expiry
        CHECK (absolute_expires_at > created_at)
);

CREATE INDEX nowv_user_sessions_user_active_idx
    ON public.nowv_user_sessions (user_id, created_at DESC)
    WHERE revoked_at IS NULL;

CREATE INDEX nowv_user_sessions_expiry_idx
    ON public.nowv_user_sessions (expires_at)
    WHERE revoked_at IS NULL;

-- Keep session records inaccessible through ordinary client roles.
ALTER TABLE public.nowv_user_sessions ENABLE ROW LEVEL SECURITY;

COMMIT;
