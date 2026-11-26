from __future__ import annotations

import secrets
from typing import Any

from postgrest import SyncPostgrestClient


class UsernameTakenError(Exception):
    pass


class EmailTakenError(Exception):
    pass


class SupabaseAuthRepository:
    """User identity and atomic login-protection operations."""

    TABLE = "nowv_users"

    USER_FIELDS = (
        "nowv_id,username,email,email_verified_at,display_name,preferred_lang,password_hash"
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
        elif "@" in identifier:
            query = query.eq("email", identifier.lower())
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

    def email_exists(self, email: str) -> bool:
        data = self._data(
            self.client.table(self.TABLE)
            .select("nowv_id")
            .eq("email", email.lower())
            .limit(1)
            .execute()
        )
        return bool(data)

    def create_user(
        self,
        *,
        username: str,
        email: str,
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
                        "email": email.lower(),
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
                if self.email_exists(email):
                    raise EmailTakenError from None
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

    def update_profile(
        self,
        *,
        user_id: str,
        display_name: str,
        preferred_lang: str,
    ) -> None:
        data = self._data(
            self.client.table(self.TABLE)
            .update({
                "display_name": display_name,
                "preferred_lang": preferred_lang,
            })
            .eq("nowv_id", user_id)
            .select("nowv_id")
            .execute()
        )
        if not isinstance(data, list) or len(data) != 1:
            raise RuntimeError("Supabase did not confirm the profile update.")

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

    def reserve_login_attempt(self, attempt_key: str) -> dict:
        data = self._data(
            self.client.rpc(
                "nowv_reserve_login_attempt",
                {
                    "p_attempt_key": attempt_key,
                    "p_max_failures": 5,
                    "p_reservation_seconds": 120,
                },
            ).execute()
        )
        if (
            not isinstance(data, list)
            or len(data) != 1
            or not isinstance(data[0], dict)
        ):
            raise RuntimeError("Invalid login reservation response.")

        result = data[0]
        admitted = result.get("admitted")
        is_locked = result.get("is_locked")
        reservation_id = result.get("reservation_id")
        retry_after = result.get("retry_after_seconds")

        if (
            not isinstance(admitted, bool)
            or not isinstance(is_locked, bool)
            or type(retry_after) is not int
            or retry_after < 0
            or (
                reservation_id is not None
                and not isinstance(reservation_id, str)
            )
            or (admitted and not reservation_id)
            or (not admitted and reservation_id is not None)
        ):
            raise RuntimeError("Invalid login reservation response.")

        return {
            "admitted": admitted,
            "is_locked": is_locked,
            "reservation_id": reservation_id,
            "retry_after_seconds": retry_after,
        }

    def complete_login_attempt(
        self,
        reservation_id: str,
        *,
        succeeded: bool,
    ) -> dict:
        data = self._data(
            self.client.rpc(
                "nowv_complete_login_attempt",
                {
                    "p_reservation_id": reservation_id,
                    "p_succeeded": succeeded,
                    "p_max_failures": 5,
                    "p_lockout_seconds": 900,
                },
            ).execute()
        )
        if (
            not isinstance(data, list)
            or len(data) != 1
            or not isinstance(data[0], dict)
        ):
            raise RuntimeError("Invalid login completion response.")

        result = data[0]
        completed = result.get("completed")
        is_locked = result.get("is_locked")
        failed_attempts = result.get("failed_attempts")
        locked_until = result.get("locked_until")

        if (
            not isinstance(completed, bool)
            or not isinstance(is_locked, bool)
            or (
                failed_attempts is None
                and completed
            )
            or (
                failed_attempts is not None
                and (
                    type(failed_attempts) is not int
                    or failed_attempts < 0
                )
            )
            or (
                locked_until is not None
                and not isinstance(locked_until, str)
            )
        ):
            raise RuntimeError("Invalid login completion response.")

        return {
            "completed": completed,
            "is_locked": is_locked,
            "failed_attempts": failed_attempts,
            "locked_until": locked_until,
        }

    def release_login_attempt(self, reservation_id: str) -> bool:
        data = self._data(
            self.client.rpc(
                "nowv_release_login_attempt",
                {"p_reservation_id": reservation_id},
            ).execute()
        )
        if (
            not isinstance(data, list)
            or len(data) != 1
            or not isinstance(data[0], dict)
            or not isinstance(data[0].get("released"), bool)
        ):
            raise RuntimeError("Invalid login release response.")
        return data[0]["released"]

    def issue_email_verification(
        self,
        *,
        user_id: str,
        token_hash: str,
        ttl_seconds: int = 1800,
    ) -> bool:
        data = self._data(
            self.client.rpc(
                "nowv_issue_email_verification",
                {
                    "p_user_id": user_id,
                    "p_token_hash": token_hash,
                    "p_ttl_seconds": ttl_seconds,
                },
            ).execute()
        )
        if (
            not isinstance(data, list)
            or len(data) != 1
            or not isinstance(data[0], dict)
            or not isinstance(data[0].get("issued"), bool)
        ):
            raise RuntimeError("Invalid email verification issue response.")
        return data[0]["issued"]

    def consume_email_verification(self, token_hash: str) -> dict:
        data = self._data(
            self.client.rpc(
                "nowv_consume_email_verification",
                {"p_token_hash": token_hash},
            ).execute()
        )
        if (
            not isinstance(data, list)
            or len(data) != 1
            or not isinstance(data[0], dict)
        ):
            raise RuntimeError("Invalid email verification response.")

        result = data[0]
        verified = result.get("verified")
        user_id = result.get("user_id")

        if (
            not isinstance(verified, bool)
            or (user_id is not None and not isinstance(user_id, str))
            or (verified and not user_id)
            or (not verified and user_id is not None)
        ):
            raise RuntimeError("Invalid email verification response.")

        return {"verified": verified, "user_id": user_id}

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
