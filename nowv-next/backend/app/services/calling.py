from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Protocol
from uuid import UUID

import aiohttp
from livekit import api
from livekit.api import room_service

from app.core.config import Settings


logger = logging.getLogger(__name__)

CALL_TOKEN_TTL_SECONDS = 3600
TERMINAL_CALL_STATUSES = {"rejected", "cancelled", "missed", "ended"}


class CallingConfigurationError(RuntimeError):
    """Calling is unavailable because server configuration is incomplete."""


class InvalidCallTokenInputError(ValueError):
    """A call token request contains invalid internal input."""


class InvalidCallRequestError(ValueError):
    """A call request contains invalid input."""


class CallNotFoundError(LookupError):
    """The call does not exist or is not accessible to this user."""


class CallConflictError(RuntimeError):
    """The requested call transition is not currently permitted."""


class CallServiceUnavailableError(RuntimeError):
    """The calling persistence service is unavailable."""


class CallingRepository(Protocol):
    def create_call(self, *, user_id: str, conversation_id: str,
                    call_type: str) -> dict: ...

    def transition_call(self, *, user_id: str, call_id: str,
                        action: str) -> dict: ...

    def list_incoming_calls(self, *, user_id: str) -> list[dict]: ...

    def list_conversation_calls(
        self, *, conversation_id: str
    ) -> list[dict]: ...

    def get_call(self, call_id: str) -> dict | None: ...


class LiveKitTokenService:
    """Issue room-scoped LiveKit tokens for authenticated call participants."""

    def __init__(self, config: Settings) -> None:
        self.config = config

    def issue_token(
        self,
        *,
        user_id: str,
        call_id: str,
        call_type: str,
    ) -> dict[str, str | int]:
        if not self.config.livekit_configured:
            raise CallingConfigurationError(
                "Real-time calling is not configured."
            )

        if (
            not isinstance(user_id, str)
            or not user_id
            or user_id != user_id.strip()
            or len(user_id) > 128
        ):
            raise InvalidCallTokenInputError("Invalid call participant.")

        if call_type not in {"voice", "video"}:
            raise InvalidCallTokenInputError("Invalid call type.")

        try:
            normalized_call_id = str(UUID(call_id))
        except (TypeError, ValueError, AttributeError):
            raise InvalidCallTokenInputError(
                "Invalid call identifier."
            ) from None

        room_name = f"nowv-call-{normalized_call_id}"
        sources = ["microphone"]
        if call_type == "video":
            sources.append("camera")

        try:
            token = (
                api.AccessToken(
                    self.config.livekit_api_key.get_secret_value(),
                    self.config.livekit_api_secret.get_secret_value(),
                )
                .with_identity(user_id)
                .with_ttl(timedelta(seconds=CALL_TOKEN_TTL_SECONDS))
                .with_grants(
                    api.VideoGrants(
                        room_join=True,
                        room=room_name,
                        can_publish=True,
                        can_subscribe=True,
                        can_publish_data=False,
                        can_publish_sources=sources,
                    )
                )
                .to_jwt()
            )
        except Exception as exc:
            raise CallingConfigurationError(
                "Could not issue a calling access token."
            ) from exc

        return {
            "server_url": self.config.livekit_url,
            "token": token,
            "expires_in_seconds": CALL_TOKEN_TTL_SECONDS,
        }


class LiveKitRoomManager:
    """Server-only LiveKit room administration."""

    def __init__(self, config: Settings) -> None:
        self.config = config

    async def delete_room(self, call_id: str) -> None:
        if not self.config.livekit_configured:
            return

        try:
            normalized_call_id = str(UUID(call_id))
        except (TypeError, ValueError, AttributeError):
            raise InvalidCallTokenInputError(
                "Invalid call identifier."
            ) from None

        room_name = f"nowv-call-{normalized_call_id}"

        async with aiohttp.ClientSession() as session:
            client = room_service.RoomService(
                session,
                self.config.livekit_url,
                self.config.livekit_api_key.get_secret_value(),
                self.config.livekit_api_secret.get_secret_value(),
            )
            await client.delete_room(
                room_service.DeleteRoomRequest(room=room_name)
            )


class CallingService:
    """Authorize and coordinate one-to-one call lifecycle operations."""

    def __init__(
        self,
        repository: CallingRepository,
        token_service: LiveKitTokenService,
        room_manager: LiveKitRoomManager | None = None,
    ) -> None:
        self.repository = repository
        self.token_service = token_service
        self.room_manager = room_manager

    @staticmethod
    def _normalize_uuid(value: str, description: str) -> str:
        try:
            return str(UUID(value))
        except (TypeError, ValueError, AttributeError):
            raise InvalidCallRequestError(
                f"Invalid {description}."
            ) from None

    def create_call(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        call_type: str,
    ) -> dict:
        normalized_conversation_id = self._normalize_uuid(
            conversation_id, "conversation identifier"
        )
        if call_type not in {"voice", "video"}:
            raise InvalidCallRequestError("Invalid call type.")
        return self.repository.create_call(
            user_id=current_user_id,
            conversation_id=normalized_conversation_id,
            call_type=call_type,
        )

    def list_incoming_calls(self, *, current_user_id: str) -> list[dict]:
        return self.repository.list_incoming_calls(user_id=current_user_id)

    def list_conversation_calls(
        self, *, current_user_id: str, conversation_id: str
    ) -> list[dict]:
        normalized_conversation_id = self._normalize_uuid(
            conversation_id, "conversation identifier"
        )
        calls = self.repository.list_conversation_calls(
            conversation_id=normalized_conversation_id
        )
        participant_calls = [
            call for call in calls
            if current_user_id in {
                call["caller_id"], call["recipient_id"]
            }
        ]
        return sorted(
            participant_calls,
            key=lambda call: call.get("created_at") or "",
        )

    def get_call(self, *, current_user_id: str, call_id: str) -> dict:
        normalized_call_id = self._normalize_uuid(
            call_id, "call identifier"
        )
        call = self.repository.get_call(normalized_call_id)
        if call is None or current_user_id not in {
            call["caller_id"], call["recipient_id"]
        }:
            raise CallNotFoundError("Call not found.")
        return call

    def issue_token(
        self, *, current_user_id: str, call_id: str
    ) -> dict[str, str | int]:
        call = self.get_call(
            current_user_id=current_user_id,
            call_id=call_id,
        )
        if call["status"] != "accepted":
            raise CallConflictError(
                "A calling token is available only after the call is accepted."
            )
        return self.token_service.issue_token(
            user_id=current_user_id,
            call_id=call["call_id"],
            call_type=call["call_type"],
        )

    async def transition_call(
        self,
        *,
        current_user_id: str,
        call_id: str,
        action: str,
    ) -> dict:
        normalized_call_id = self._normalize_uuid(
            call_id, "call identifier"
        )
        if action not in {"accept", "reject", "cancel", "end"}:
            raise InvalidCallRequestError("Invalid call action.")

        call = self.repository.transition_call(
            user_id=current_user_id,
            call_id=normalized_call_id,
            action=action,
        )

        if (
            call["status"] == "ended"
            and self.room_manager is not None
        ):
            try:
                await self.room_manager.delete_room(call["call_id"])
            except Exception:
                # The database transition is authoritative. A room-cleanup
                # failure must not undo or conceal the completed call action.
                logger.exception(
                    "LiveKit room cleanup failed for call %s",
                    call["call_id"],
                )

        return call
