from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from postgrest import SyncPostgrestClient


class SupabaseCallsRepository:
    """Database operations for private one-to-one live audio calls."""

    CALL_FIELDS = (
        "call_id,conversation_id,caller_id,callee_id,status,"
        "created_at,expires_at,accepted_at,ended_at"
    )
    SIGNAL_FIELDS = (
        "signal_id,call_id,sender_id,signal_type,payload,created_at"
    )

    def __init__(self, client: SyncPostgrestClient) -> None:
        self.client = client

    @staticmethod
    def _data(response: Any) -> Any:
        if not hasattr(response, "data"):
            raise RuntimeError("Supabase returned an invalid response.")
        return response.data

    @classmethod
    def _rows(cls, response: Any, *, description: str) -> list[dict]:
        data = cls._data(response)
        if not isinstance(data, list) or any(
            not isinstance(item, dict) for item in data
        ):
            raise RuntimeError(
                f"Supabase returned an invalid {description} result."
            )
        return data

    @staticmethod
    def _uuid(value: Any, *, description: str) -> str:
        if not isinstance(value, str):
            raise RuntimeError(f"Supabase returned an invalid {description}.")
        try:
            return str(UUID(value))
        except ValueError:
            raise RuntimeError(
                f"Supabase returned an invalid {description}."
            ) from None

    @classmethod
    def _call_result(cls, row: dict) -> dict:
        result = dict(row)
        result["call_id"] = cls._uuid(
            result.get("call_id"),
            description="call ID",
        )
        result["conversation_id"] = cls._uuid(
            result.get("conversation_id"),
            description="conversation ID",
        )

        for field in ("caller_id", "callee_id", "status", "created_at", "expires_at"):
            if not isinstance(result.get(field), str) or not result[field]:
                raise RuntimeError("Supabase returned an invalid call record.")

        return result

    def is_conversation_member(
        self,
        *,
        conversation_id: str,
        user_id: str,
    ) -> bool:
        rows = self._rows(
            self.client.table("nowv_conversation_participants")
            .select("user_id")
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute(),
            description="conversation membership",
        )
        return len(rows) == 1

    def create_call(
        self,
        *,
        conversation_id: str,
        caller_id: str,
        callee_id: str,
    ) -> dict:
        data = self._rows(
            self.client.rpc(
                "nowv_create_audio_call",
                {
                    "p_conversation_id": conversation_id,
                    "p_caller_id": caller_id,
                    "p_callee_id": callee_id,
                },
            ).execute(),
            description="created call",
        )
        if len(data) != 1:
            raise RuntimeError("Supabase did not confirm call creation.")
        row = data[0]
        for field in ("call_id", "status", "created_at", "expires_at"):
            if not isinstance(row.get(field), str) or not row[field]:
                raise RuntimeError("Supabase returned an invalid created call.")
        row["call_id"] = self._uuid(
            row["call_id"],
            description="call ID",
        )
        row["conversation_id"] = self._uuid(
            conversation_id,
            description="conversation ID",
        )
        row["caller_id"] = caller_id
        row["callee_id"] = callee_id
        return row

    def get_call(self, call_id: str) -> dict | None:
        data = self._rows(
            self.client.table("nowv_calls")
            .select(self.CALL_FIELDS)
            .eq("call_id", call_id)
            .limit(1)
            .execute(),
            description="call",
        )
        if not data:
            return None
        if len(data) != 1:
            raise RuntimeError("Supabase returned an invalid call record.")
        return self._call_result(data[0])

    def list_incoming_calls(
        self,
        *,
        callee_id: str,
        limit: int = 20,
    ) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("Invalid incoming call limit.")

        now = datetime.now(timezone.utc).isoformat()
        rows = self._rows(
            self.client.table("nowv_calls")
            .select(self.CALL_FIELDS)
            .eq("callee_id", callee_id)
            .eq("status", "ringing")
            .gt("expires_at", now)
            .order("created_at", desc=True)
            .limit(limit)
            .execute(),
            description="incoming calls",
        )
        if len(rows) > limit:
            raise RuntimeError("Supabase returned too many incoming calls.")

        results = []
        for row in rows:
            call = self._call_result(row)
            if (
                call["callee_id"] != callee_id
                or call["status"] != "ringing"
            ):
                raise RuntimeError(
                    "Supabase returned an invalid incoming call."
                )
            results.append(call)
        return results

    def transition_call(
        self,
        *,
        call_id: str,
        actor_id: str,
        action: str,
    ) -> dict:
        data = self._rows(
            self.client.rpc(
                "nowv_transition_audio_call",
                {
                    "p_call_id": call_id,
                    "p_actor_id": actor_id,
                    "p_action": action,
                },
            ).execute(),
            description="call transition",
        )
        if len(data) != 1:
            raise RuntimeError(
                "Supabase returned an invalid call transition."
            )

        row = data[0]
        succeeded = row.get("succeeded")
        status = row.get("resulting_status")

        if type(succeeded) is not bool:
            raise RuntimeError(
                "Supabase returned an invalid call transition."
            )
        if status is not None and (
            not isinstance(status, str) or not status
        ):
            raise RuntimeError(
                "Supabase returned an invalid call transition."
            )

        return {
            "succeeded": succeeded,
            "status": status,
        }

    def send_signal(
        self,
        *,
        call_id: str,
        sender_id: str,
        signal_type: str,
        payload: dict,
    ) -> int | None:
        result = self._data(
            self.client.rpc(
                "nowv_send_audio_signal",
                {
                    "p_call_id": call_id,
                    "p_sender_id": sender_id,
                    "p_signal_type": signal_type,
                    "p_payload": payload,
                },
            ).execute()
        )
        if result is None:
            return None
        if type(result) is not int or result < 1:
            raise RuntimeError(
                "Supabase returned an invalid call signal ID."
            )
        return result

    def list_signals(
        self,
        *,
        call_id: str,
        recipient_id: str,
        after_signal_id: int,
        limit: int = 100,
    ) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid call signal limit.")

        if type(after_signal_id) is not int or after_signal_id < 0:
            raise ValueError("Invalid call signal cursor.")

        rows = self._rows(
            self.client.table("nowv_call_signals")
            .select(self.SIGNAL_FIELDS)
            .eq("call_id", call_id)
            .eq("recipient_id", recipient_id)
            .gt("signal_id", after_signal_id)
            .order("signal_id")
            .limit(limit)
            .execute(),
            description="call signals",
        )

        results = []
        for row in rows:
            signal_id = row.get("signal_id")
            if type(signal_id) is not int or signal_id < 1:
                raise RuntimeError(
                    "Supabase returned an invalid call signal."
                )
            if row.get("call_id") != call_id:
                raise RuntimeError(
                    "Supabase returned a signal for another call."
                )
            if row.get("sender_id") == recipient_id:
                raise RuntimeError(
                    "Supabase returned a signal with an invalid recipient."
                )
            if row.get("signal_type") not in (
                "offer",
                "answer",
                "ice_candidate",
            ):
                raise RuntimeError(
                    "Supabase returned an invalid signal type."
                )
            if not isinstance(row.get("payload"), dict):
                raise RuntimeError(
                    "Supabase returned an invalid signal payload."
                )

            results.append({
                "signal_id": signal_id,
                "call_id": call_id,
                "sender_id": row["sender_id"],
                "signal_type": row["signal_type"],
                "payload": row["payload"],
                "created_at": row.get("created_at"),
            })

        return results
