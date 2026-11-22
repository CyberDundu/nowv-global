from datetime import datetime, timedelta
from typing import Any

from postgrest import SyncPostgrestClient
from uuid import UUID

from app.services.sessions import SessionRecord


class SupabaseSessionRepository:
    """Supabase implementation of the session repository contract."""

    TABLE_NAME = "nowv_user_sessions"

    def __init__(self, client: SyncPostgrestClient) -> None:
        self.client = client

    @staticmethod
    def _require_data(response: Any) -> Any:
        if not hasattr(response, "data"):
            raise RuntimeError("Supabase returned an invalid response.")
        return response.data

    @staticmethod
    def _parse_datetime(value: Any) -> datetime:
        if not isinstance(value, str):
            raise RuntimeError("Supabase returned an invalid session timestamp.")

        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise RuntimeError(
                "Supabase returned an invalid session timestamp."
            ) from None

        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise RuntimeError("Supabase returned a timezone-naive timestamp.")

        return parsed

    def create_session(
        self,
        *,
        user_id: str,
        token_hash: str,
        device_name: str | None,
        user_agent: str | None,
        created_at: datetime,
        expires_at: datetime,
        absolute_expires_at: datetime,
    ) -> str:
        payload = {
            "user_id": user_id,
            "token_hash": token_hash,
            "device_name": device_name,
            "user_agent": user_agent,
            "created_at": created_at.isoformat(),
            "last_seen_at": created_at.isoformat(),
            "expires_at": expires_at.isoformat(),
            "absolute_expires_at": absolute_expires_at.isoformat(),
        }

        response = (
            self.client
            .table(self.TABLE_NAME)
            .insert(payload)
            .execute()
        )
        data = self._require_data(response)

        if not isinstance(data, list) or len(data) != 1:
            raise RuntimeError("Supabase did not confirm session creation.")

        session_id = data[0].get("id")

        try:
            return str(UUID(str(session_id)))
        except (ValueError, TypeError, AttributeError):
            raise RuntimeError(
                "Supabase returned an invalid session identifier."
            ) from None

    def authenticate_and_renew(
        self,
        *,
        token_hash: str,
        now: datetime,
        inactivity_timeout: timedelta,
    ) -> SessionRecord | None:
        seconds = int(inactivity_timeout.total_seconds())

        response = self.client.rpc(
            "nowv_authenticate_and_renew_session",
            {
                "p_token_hash": token_hash,
                "p_inactivity_timeout_seconds": seconds,
            },
        ).execute()

        data = self._require_data(response)

        if not data:
            return None

        if not isinstance(data, list) or len(data) != 1:
            raise RuntimeError("Supabase returned an invalid session result.")

        row = data[0]

        try:
            return SessionRecord(
                session_id=str(UUID(str(row["session_id"]))),
                user_id=str(row["user_id"]),
                expires_at=self._parse_datetime(row["expires_at"]),
                absolute_expires_at=self._parse_datetime(
                    row["absolute_expires_at"]
                ),
            )
        except (KeyError, TypeError, ValueError):
            raise RuntimeError(
                "Supabase returned incomplete session information."
            ) from None

    def revoke_session(
        self,
        *,
        token_hash: str,
        revoked_at: datetime,
    ) -> bool:
        response = self.client.rpc(
            "nowv_revoke_session",
            {"p_token_hash": token_hash},
        ).execute()

        data = self._require_data(response)

        if not isinstance(data, bool):
            raise RuntimeError("Supabase returned an invalid revocation result.")

        return data

    def revoke_all_sessions(
        self,
        *,
        user_id: str,
        revoked_at: datetime,
    ) -> int:
        response = self.client.rpc(
            "nowv_revoke_all_user_sessions",
            {"p_user_id": user_id},
        ).execute()

        data = self._require_data(response)

        if isinstance(data, bool) or not isinstance(data, int) or data < 0:
            raise RuntimeError("Supabase returned an invalid revocation count.")

        return data
