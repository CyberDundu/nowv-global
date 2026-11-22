from __future__ import annotations

import secrets
from typing import Any

from postgrest import SyncPostgrestClient


class UsernameTakenError(Exception):
    pass


class SupabaseAuthRepository:
    """User identity and atomic login-protection operations."""

    TABLE = "nowv_users"

    USER_FIELDS = (
        "nowv_id,username,display_name,preferred_lang,password_hash"
    )

    def __init__(self, client: SyncPostgrestClient) -> None:
        self.client = client

    @staticmethod
    def _data(response: Any) -> Any:
        if not hasattr(response, "data"):
            raise RuntimeError("Supabase returned an invalid response.")
        return response.data

    def get_user_by_identifier(self, identifier: str) -> dict | None:
        query = self.client.table(self.TABLE).select(self.USER_FIELDS)

        if identifier.upper().startswith("NOWV-"):
            query = query.eq("nowv_id", identifier.upper())
        else:
            query = query.eq("username", identifier.lower())

        data = self._data(query.limit(1).execute())

        if not data:
            return None
        if not isinstance(data, list) or len(data) != 1:
            raise RuntimeError("Supabase returned an invalid user result.")
        return data[0]

    def get_user_by_id(self, user_id: str) -> dict | None:
        data = self._data(
            self.client.table(self.TABLE)
            .select(self.USER_FIELDS)
            .eq("nowv_id", user_id)
            .limit(1)
            .execute()
        )
        if not data:
            return None
        if not isinstance(data, list) or len(data) != 1:
            raise RuntimeError("Supabase returned an invalid user result.")
        return data[0]

    def username_exists(self, username: str) -> bool:
        data = self._data(
            self.client.table(self.TABLE)
            .select("nowv_id")
            .eq("username", username.lower())
            .limit(1)
            .execute()
        )
        return bool(data)

    def create_user(
        self,
        *,
        username: str,
        display_name: str,
        preferred_lang: str,
        password_hash: str,
    ) -> dict:
        for _ in range(5):
            user_id = f"NOWV-{secrets.token_hex(4).upper()}"

            try:
                data = self._data(
                    self.client.table(self.TABLE)
                    .insert({
                        "nowv_id": user_id,
                        "username": username.lower(),
                        "display_name": display_name,
                        "preferred_lang": preferred_lang,
                        "password_hash": password_hash,
                    })
                    .execute()
                )
            except Exception as exc:
                if getattr(exc, "code", None) != "23505":
                    raise
                if self.username_exists(username):
                    raise UsernameTakenError from None
                continue

            if isinstance(data, list) and len(data) == 1:
                return data[0]

            created = self.get_user_by_id(user_id)
            if created is not None:
                return created

            raise RuntimeError("Supabase did not confirm account creation.")

        raise RuntimeError("Could not allocate a unique NowV ID.")

    def update_password_hash(
        self,
        *,
        user_id: str,
        old_hash: str,
        new_hash: str,
    ) -> None:
        # Conditional update prevents overwriting a concurrent password change.
        self._data(
            self.client.table(self.TABLE)
            .update({"password_hash": new_hash})
            .eq("nowv_id", user_id)
            .eq("password_hash", old_hash)
            .execute()
        )

    def claim_username(self, *, user_id: str, username: str) -> None:
        try:
            data = self._data(
                self.client.table(self.TABLE)
                .update({"username": username.lower()})
                .eq("nowv_id", user_id)
                .is_("username", "null")
                .select("nowv_id")
                .execute()
            )
        except Exception as exc:
            if getattr(exc, "code", None) == "23505":
                raise UsernameTakenError from None
            raise

        if not data:
            raise UsernameTakenError

        if not isinstance(data, list) or len(data) != 1:
            raise RuntimeError("Supabase returned an invalid username update.")

    def is_login_locked(self, attempt_key: str) -> bool:
        data = self._data(
            self.client.rpc(
                "nowv_check_login_lockout",
                {"p_attempt_key": attempt_key},
            ).execute()
        )
        if not isinstance(data, list) or len(data) != 1:
            raise RuntimeError("Invalid login lockout response.")
        return data[0].get("is_locked") is True

    def record_failed_login(self, attempt_key: str) -> None:
        self._data(
            self.client.rpc(
                "nowv_record_failed_login",
                {
                    "p_attempt_key": attempt_key,
                    "p_max_failures": 5,
                    "p_lockout_seconds": 900,
                },
            ).execute()
        )

    def reset_login_attempts(self, attempt_key: str) -> None:
        self._data(
            self.client.rpc(
                "nowv_reset_login_attempts",
                {"p_attempt_key": attempt_key},
            ).execute()
        )

    def consume_rate_limit(
        self,
        *,
        scope: str,
        subject_hash: str,
        max_requests: int,
        window_seconds: int,
    ) -> dict:
        data = self._data(
            self.client.rpc(
                "nowv_consume_rate_limit",
                {
                    "p_scope": scope,
                    "p_subject_hash": subject_hash,
                    "p_max_requests": max_requests,
                    "p_window_seconds": window_seconds,
                },
            ).execute()
        )

        if not isinstance(data, list) or len(data) != 1:
            raise RuntimeError("Invalid rate-limit response.")

        result = data[0]
        if not isinstance(result, dict):
            raise RuntimeError("Invalid rate-limit response.")

        allowed = result.get("allowed")
        remaining = result.get("remaining")
        retry_after = result.get("retry_after_seconds")
        reset_at = result.get("reset_at")

        if (
            not isinstance(allowed, bool)
            or not isinstance(remaining, int)
            or not isinstance(retry_after, int)
            or (reset_at is not None and not isinstance(reset_at, str))
        ):
            raise RuntimeError("Invalid rate-limit response.")

        return {
            "allowed": allowed,
            "remaining": remaining,
            "retry_after_seconds": retry_after,
            "reset_at": reset_at,
        }
