from __future__ import annotations

import json
from typing import Any
from uuid import UUID


class InvalidCallInputError(ValueError):
    pass


class CallNotFoundError(LookupError):
    pass


class CallForbiddenError(PermissionError):
    pass


class CallStateConflictError(RuntimeError):
    pass


class CallsService:
    """Authorization and validation for one-to-one live audio calls."""

    SIGNAL_TYPES = {"offer", "answer", "ice_candidate"}
    ACTIONS = {"accept", "reject", "cancel", "end"}

    MAX_INTERPRET_AUDIO_BYTES = 1024 * 1024

    def __init__(
        self,
        repository: Any,
        *,
        profile_repository: Any = None,
        translation_service: Any = None,
    ) -> None:
        self.repository = repository
        self.profile_repository = profile_repository
        self.translation_service = translation_service

    def interpret_audio_segment(
        self,
        *,
        call_id: str,
        speaker_id: str,
        audio_bytes: bytes,
        mime_type: str,
    ) -> dict:
        """Transcribe and translate a short segment without storing its audio."""
        call_id = self._normalize_uuid(call_id, field="call ID")
        speaker_id = self._normalize_user_id(speaker_id)
        call = self._get_authorized_call(call_id, speaker_id)

        if call["status"] != "accepted":
            raise CallStateConflictError(
                "Audio can only be interpreted during an accepted call."
            )

        if self.profile_repository is None or self.translation_service is None:
            raise RuntimeError("Live interpretation is not configured.")

        if not isinstance(audio_bytes, bytes) or not (
            1 <= len(audio_bytes) <= self.MAX_INTERPRET_AUDIO_BYTES
        ):
            raise InvalidCallInputError("Audio segment is empty or too large.")

        if not isinstance(mime_type, str):
            raise InvalidCallInputError("Unsupported audio format.")
        mime_type = mime_type.split(";", 1)[0].strip().lower()
        if mime_type not in {
            "audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav"
        }:
            raise InvalidCallInputError("Unsupported audio format.")

        if speaker_id == call["caller_id"]:
            listener_id = call["callee_id"]
        else:
            listener_id = call["caller_id"]

        speaker_profile = self.profile_repository.get_user_profile(speaker_id)
        listener_profile = self.profile_repository.get_user_profile(listener_id)
        if not isinstance(speaker_profile, dict) or not isinstance(
            listener_profile, dict
        ):
            raise InvalidCallInputError(
                "Both participants need a supported language preference."
            )

        source_language = speaker_profile.get("preferred_lang")
        target_language = listener_profile.get("preferred_lang")
        try:
            self.translation_service.validate_language(source_language)
            self.translation_service.validate_language(target_language)
        except ValueError:
            raise InvalidCallInputError(
                "Both participants need a supported language preference."
            ) from None

        transcription, translation = (
            self.translation_service.transcribe_and_translate(
                audio_bytes,
                mime_type,
                source_language,
                target_language,
            )
        )
        if not isinstance(transcription, str) or not isinstance(
            translation, str
        ):
            raise RuntimeError("Speech interpretation returned an invalid result.")

        return {
            "transcription": transcription,
            "translation": translation,
            "source_language": source_language,
            "target_language": target_language,
        }

    @staticmethod
    def _normalize_uuid(value: str, *, field: str) -> str:
        if not isinstance(value, str):
            raise InvalidCallInputError(f"Invalid {field}.")
        try:
            return str(UUID(value))
        except ValueError:
            raise InvalidCallInputError(f"Invalid {field}.") from None

    @staticmethod
    def _normalize_user_id(value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise InvalidCallInputError("Invalid user ID.")
        if len(value) > 40:
            raise InvalidCallInputError("Invalid user ID.")
        return value

    def _require_membership(
        self,
        *,
        conversation_id: str,
        user_id: str,
    ) -> None:
        if not self.repository.is_conversation_member(
            conversation_id=conversation_id,
            user_id=user_id,
        ):
            raise CallForbiddenError("You are not a conversation member.")

    def _get_authorized_call(self, call_id: str, user_id: str) -> dict:
        call = self.repository.get_call(call_id)
        if call is None:
            raise CallNotFoundError("Call not found.")
        if user_id not in (call["caller_id"], call["callee_id"]):
            raise CallForbiddenError("You are not a participant in this call.")
        return call

    def create_call(
        self,
        *,
        conversation_id: str,
        caller_id: str,
        callee_id: str,
    ) -> dict:
        conversation_id = self._normalize_uuid(
            conversation_id,
            field="conversation ID",
        )
        caller_id = self._normalize_user_id(caller_id)
        callee_id = self._normalize_user_id(callee_id)

        if caller_id == callee_id:
            raise InvalidCallInputError("You cannot call yourself.")

        self._require_membership(
            conversation_id=conversation_id,
            user_id=caller_id,
        )
        self._require_membership(
            conversation_id=conversation_id,
            user_id=callee_id,
        )

        return self.repository.create_call(
            conversation_id=conversation_id,
            caller_id=caller_id,
            callee_id=callee_id,
        )

    def get_call(self, *, call_id: str, user_id: str) -> dict:
        call_id = self._normalize_uuid(call_id, field="call ID")
        user_id = self._normalize_user_id(user_id)
        return self._get_authorized_call(call_id, user_id)

    def list_incoming_calls(
        self,
        *,
        callee_id: str,
        limit: int = 20,
    ) -> list[dict]:
        callee_id = self._normalize_user_id(callee_id)
        if type(limit) is not int or not 1 <= limit <= 20:
            raise InvalidCallInputError("Invalid incoming call limit.")
        return self.repository.list_incoming_calls(
            callee_id=callee_id,
            limit=limit,
        )

    def transition_call(
        self,
        *,
        call_id: str,
        actor_id: str,
        action: str,
    ) -> dict:
        call_id = self._normalize_uuid(call_id, field="call ID")
        actor_id = self._normalize_user_id(actor_id)

        if action not in self.ACTIONS:
            raise InvalidCallInputError("Invalid call action.")

        call = self._get_authorized_call(call_id, actor_id)

        if action in {"accept", "reject"} and actor_id != call["callee_id"]:
            raise CallForbiddenError("Only the invited user can respond.")
        if action == "cancel" and actor_id != call["caller_id"]:
            raise CallForbiddenError("Only the caller can cancel.")
        if action == "end" and call["status"] != "accepted":
            raise CallStateConflictError("Only an accepted call can be ended.")

        result = self.repository.transition_call(
            call_id=call_id,
            actor_id=actor_id,
            action=action,
        )
        if not result["succeeded"]:
            action_labels = {
                "accept": "accepted",
                "reject": "rejected",
                "cancel": "cancelled",
                "end": "ended",
            }
            raise CallStateConflictError(
                f"Call cannot be {action_labels[action]} from its current state."
            )
        return result

    @classmethod
    def _validate_payload(
        cls,
        *,
        signal_type: str,
        payload: dict,
    ) -> dict:
        if signal_type not in cls.SIGNAL_TYPES:
            raise InvalidCallInputError("Invalid signal type.")
        if not isinstance(payload, dict):
            raise InvalidCallInputError("Invalid signal payload.")

        try:
            encoded = json.dumps(
                payload,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError, UnicodeError):
            raise InvalidCallInputError("Invalid signal payload.") from None

        if len(encoded) > 16000:
            raise InvalidCallInputError("Signal payload is too large.")

        if signal_type in {"offer", "answer"}:
            sdp = payload.get("sdp")
            if not isinstance(sdp, str) or not 1 <= len(sdp) <= 12000:
                raise InvalidCallInputError("Invalid session description.")
        else:
            candidate = payload.get("candidate")
            if (
                not isinstance(candidate, str)
                or not 1 <= len(candidate) <= 4000
            ):
                raise InvalidCallInputError("Invalid ICE candidate.")

        return payload

    def send_signal(
        self,
        *,
        call_id: str,
        sender_id: str,
        signal_type: str,
        payload: dict,
    ) -> int | None:
        call_id = self._normalize_uuid(call_id, field="call ID")
        sender_id = self._normalize_user_id(sender_id)
        call = self._get_authorized_call(call_id, sender_id)
        payload = self._validate_payload(
            signal_type=signal_type,
            payload=payload,
        )

        if signal_type == "offer" and (
            sender_id != call["caller_id"] or call["status"] != "ringing"
        ):
            raise CallStateConflictError("Offer is not valid in this call state.")
        if signal_type == "answer" and (
            sender_id != call["callee_id"] or call["status"] != "accepted"
        ):
            raise CallStateConflictError("Answer is not valid in this call state.")
        if signal_type == "ice_candidate" and call["status"] not in (
            "ringing",
            "accepted",
        ):
            raise CallStateConflictError(
                "ICE candidate is not valid in this call state."
            )
        if (
            signal_type == "ice_candidate"
            and call["status"] == "ringing"
            and sender_id != call["caller_id"]
        ):
            raise CallStateConflictError(
                "ICE candidate is not valid before acceptance."
            )

        return self.repository.send_signal(
            call_id=call_id,
            sender_id=sender_id,
            signal_type=signal_type,
            payload=payload,
        )

    def list_signals(
        self,
        *,
        call_id: str,
        recipient_id: str,
        after_signal_id: int = 0,
    ) -> list[dict]:
        call_id = self._normalize_uuid(call_id, field="call ID")
        recipient_id = self._normalize_user_id(recipient_id)

        if type(after_signal_id) is not int or after_signal_id < 0:
            raise InvalidCallInputError("Invalid signal cursor.")

        self._get_authorized_call(call_id, recipient_id)

        return self.repository.list_signals(
            call_id=call_id,
            recipient_id=recipient_id,
            after_signal_id=after_signal_id,
        )
