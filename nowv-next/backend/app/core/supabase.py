from postgrest import SyncPostgrestClient

from app.core.config import Settings


def create_supabase_client(
    config: Settings,
) -> SyncPostgrestClient | None:
    """Create a server-side, database-only PostgREST client."""

    if not config.supabase_configured:
        return None

    if config.supabase_url is None or config.supabase_service_key is None:
        raise RuntimeError("Supabase configuration is incomplete.")

    service_key = config.supabase_service_key.get_secret_value()

    return SyncPostgrestClient(
        base_url=f"{config.supabase_url.rstrip('/')}/rest/v1",
        headers={
            "apikey": service_key,
            "Authorization": f"Bearer {service_key}",
        },
    )
