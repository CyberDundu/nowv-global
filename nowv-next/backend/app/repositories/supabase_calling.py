from __future__ import annotations

from uuid import UUID
from typing import Any

from app.services.calling import (
    CallConflictError,
    CallNotFoundError,
    CallServiceUnavailableError,
    InvalidCallRequestError,
)


class SupabaseCallingRepository:
    """Server-side persistence for private one-to-one call records."""

    TABLE = "nowv_calls"

    def __init__(self, client: Any) -> None:
        self.client = client

    @staticmethod
    def _uuid(value: Any, description: str) -> str:
        if not isinstance(value, str):
            raise CallServiceUnavailableError(
                f"Database returned an invalid {description}."
            )
        try:
            return str(UUID(value))
        except ValueError:
            raise CallServiceUnavailableError(
                f"Database returned an invalid {description}."
            ) from None

    @classmethod
    def _record(cls, value: Any) -> dict:
        if not isinstance(value, dict):
            raise CallServiceUnavailableError(
                "Database returned an invalid call record."
            )

        result = dict(value)
        result["call_id"] = cls._uuid(
            result.get("call_id"), "call identifier"
        )
        result["conversation_id"] = cls._uuid(
            result.get("conversation_id"), "conversation identifier"
        )

        if not isinstance(result.get("caller_id"), str):
            raise CallServiceUnavailableError(
                "Database returned an invalid call participant."
            )
        if (
            "recipient_id" in result
            and not isinstance(result["recipient_id"], str)
        ):
            raise CallServiceUnavailableError(
                "Database returned an invalid call participant."
            )

        if result.get("call_type") not in {"voice", "video"}:
            raise CallServiceUnavailableError(
                "Database returned an invalid call type."
            )

        if result.get("status") not in {
            "ringing", "accepted", "rejected",
            "cancelled", "missed", "ended",
        }:
            raise CallServiceUnavailableError(
                "Database returned an invalid call status."
            )

        return result

    @staticmethod
    def _raise_database_error(exc: Exception) -> None:
        code = getattr(exc, "code", None)

        if code == "P0002":
            raise CallNotFoundError("Call not found.") from exc
        if code == "22023":
            raise InvalidCallRequestError("Invalid call request.") from exc
        if code == "55000":
            raise CallConflictError(
                "The call is no longer in a state that permits this action."
            ) from exc

        raise CallServiceUnavailableError(
            "The calling database operation failed."
        ) from exc

    def _rpc(self, function_name: str, params: dict) -> Any:
        try:
            response = self.client.rpc(function_name, params).execute()
            if not hasattr(response, "data"):
                raise CallServiceUnavailableError(
                    "Database returned an invalid response."
                )
            return response.data
        except (
            CallNotFoundError,
            CallConflictError,
            InvalidCallRequestError,
            CallServiceUnavailableError,
        ):
            raise
        except Exception as exc:
            self._raise_database_error(exc)

    def create_call(
        self,
        *,
        user_id: str,
        conversation_id: str,
        call_type: str,
    ) -> dict:
        data = self._rpc(
            "nowv_create_call",
            {
                "p_user_id": user_id,
                "p_conversation_id": conversation_id,
                "p_call_type": call_type,
            },
        )
        return self._record(data)

    def transition_call(
        self,
        *,
        user_id: str,
        call_id: str,
        action: str,
    ) -> dict:
        data = self._rpc(
            "nowv_transition_call",
            {
                "p_user_id": user_id,
                "p_call_id": call_id,
                "p_action": action,
            },
        )
        return self._record(data)

    def list_incoming_calls(self, *, user_id: str) -> list[dict]:
        data = self._rpc(
            "nowv_list_incoming_calls",
            {"p_user_id": user_id},
        )
        if not isinstance(data, list):
            raise CallServiceUnavailableError(
                "Database returned an invalid incoming-call list."
            )
        return [self._record(item) for item in data]

    def list_conversation_calls(
        self, *, conversation_id: str
    ) -> list[dict]:
        try:
            response = (
                self.client.table(self.TABLE)
                .select("*")
                .eq("conversation_id", conversation_id)
                .limit(100)
                .execute()
            )
            data = getattr(response, "data", None)
            if not isinstance(data, list):
                raise CallServiceUnavailableError(
                    "Database returned an invalid conversation call history."
                )
            return [self._record(item) for item in data]
        except CallServiceUnavailableError:
            raise
        except Exception as exc:
            self._raise_database_error(exc)

    def get_call(self, call_id: str) -> dict | None:
        try:
            response = (
                self.client.table(self.TABLE)
                .select("*")
                .eq("call_id", call_id)
                .limit(1)
                .execute()
            )
            data = getattr(response, "data", None)
            if not isinstance(data, list):
                raise CallServiceUnavailableError(
                    "Database returned an invalid call lookup."
                )
            if not data:
                return None
            if len(data) != 1:
                raise CallServiceUnavailableError(
                    "Database returned an ambiguous call lookup."
                )
            return self._record(data[0])
        except CallServiceUnavailableError:
            raise
        except Exception as exc:
            self._raise_database_error(exc)
