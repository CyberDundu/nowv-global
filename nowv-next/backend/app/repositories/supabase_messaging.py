from __future__ import annotations

from datetime import datetime

from typing import Any
from uuid import UUID

from postgrest import SyncPostgrestClient
from postgrest.exceptions import APIError

from app.repositories.messaging_errors import (
    RepositoryInvalidInputError,
    RepositoryRecordNotFoundError,
)


class SupabaseMessagingRepository:
    """Database access for private one-to-one messaging."""

    USERS_TABLE = "nowv_users"
    CONVERSATIONS_TABLE = "nowv_conversations"
    PARTICIPANTS_TABLE = "nowv_conversation_participants"
    MESSAGES_TABLE = "nowv_messages"

    USER_FIELDS = "nowv_id,username,display_name,preferred_lang"
    CONVERSATION_FIELDS = (
        "conversation_id,direct_user_low,direct_user_high,"
        "created_at,updated_at"
    )
    MESSAGE_FIELDS = (
        "message_id,conversation_id,sender_id,body,created_at,updated_at,"
        "message_type,shared_product_snapshot,audio_duration_ms,transcription,"
        "transcription_language,translated_text,source_language,"
        "target_language,translated_audio_available,translated_text_audio_available,"
        "attachment_mime_type,attachment_filename,attachment_size_bytes,"
        "attachment_kind,attachment_caption,"
        "edited_at,deleted_at,reply_to_message_id,forwarded_from_message_id,"
        "marketplace_offer_id"
    )
    PRIVATE_VOICE_FIELDS = (
        "message_id,conversation_id,audio_storage_path,audio_mime_type,"
        "translated_audio_storage_path,translated_audio_mime_type,"
        "translated_text,target_language,message_type"
    )
    PRIVATE_ATTACHMENT_FIELDS = (
        "message_id,conversation_id,attachment_storage_path,"
        "attachment_mime_type,attachment_filename,attachment_size_bytes,"
        "attachment_kind,message_type"
    )

    def __init__(self, client: SyncPostgrestClient) -> None:
        self.client = client

    @staticmethod
    def _data(response: Any) -> Any:
        if not hasattr(response, "data"):
            raise RuntimeError("Supabase returned an invalid response.")
        return response.data

    def _execute_action_rpc(self, function_name: str, params: dict) -> Any:
        """Translate expected PostgreSQL action errors into repository errors."""
        try:
            return self.client.rpc(function_name, params).execute()
        except APIError as exc:
            if exc.code == "P0002":
                raise RepositoryRecordNotFoundError(
                    "Message not found or action not permitted."
                ) from exc
            if exc.code == "22023":
                raise RepositoryInvalidInputError(
                    "Invalid message action input."
                ) from exc
            raise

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

    def get_user_profile(self, user_id: str) -> dict | None:
        """Retrieve only the public profile fields for an exact NowV ID."""
        data = self._rows(
            self.client.table(self.USERS_TABLE)
            .select(self.USER_FIELDS)
            .eq("nowv_id", user_id)
            .limit(1)
            .execute(),
            description="user profile",
        )
        if not data:
            return None
        if len(data) != 1:
            raise RuntimeError("Supabase returned an invalid user profile.")
        return data[0]

    def search_users(
        self,
        *,
        current_user_id: str,
        username_prefix: str,
        limit: int = 20,
    ) -> list[dict]:
        """Find public profiles by username prefix, excluding the caller."""
        data = self._rows(
            self.client.table(self.USERS_TABLE)
            .select(self.USER_FIELDS)
            .ilike("username", f"{username_prefix}%")
            .neq("nowv_id", current_user_id)
            .order("username")
            .limit(limit)
            .execute(),
            description="user search",
        )
        return data

    def create_or_get_direct_conversation(
        self,
        *,
        user_id: str,
        other_user_id: str,
    ) -> dict:
        """Use the database RPC to atomically create or retrieve a pair."""
        if user_id == other_user_id:
            raise ValueError("A user cannot message themselves.")

        data = self._rows(
            self.client.rpc(
                "nowv_get_or_create_direct_conversation",
                {
                    "p_user_id": user_id,
                    "p_other_user_id": other_user_id,
                },
            ).execute(),
            description="direct conversation",
        )

        if len(data) != 1:
            raise RuntimeError(
                "Supabase returned an invalid conversation result."
            )

        result = data[0]
        conversation_id = self._uuid(
            result.get("conversation_id"),
            description="conversation ID",
        )
        created = result.get("created")

        if type(created) is not bool:
            raise RuntimeError(
                "Supabase returned an invalid conversation result."
            )

        return {
            "conversation_id": conversation_id,
            "created": created,
        }

    def is_conversation_member(
        self,
        *,
        conversation_id: str,
        user_id: str,
    ) -> bool:
        """Check membership explicitly; the service-role client bypasses RLS."""
        data = self._rows(
            self.client.table(self.PARTICIPANTS_TABLE)
            .select("user_id")
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute(),
            description="conversation membership",
        )
        return len(data) == 1

    def get_conversation(self, conversation_id: str) -> dict | None:
        data = self._rows(
            self.client.table(self.CONVERSATIONS_TABLE)
            .select(self.CONVERSATION_FIELDS)
            .eq("conversation_id", conversation_id)
            .limit(1)
            .execute(),
            description="conversation",
        )
        if not data:
            return None
        if len(data) != 1:
            raise RuntimeError("Supabase returned an invalid conversation.")
        return data[0]

    def list_conversations(
        self,
        *,
        user_id: str,
        limit: int = 50,
    ) -> list[dict]:
        """List a user's direct conversations and the other participant."""
        memberships = self._rows(
            self.client.table(self.PARTICIPANTS_TABLE)
            .select("conversation_id,joined_at")
            .eq("user_id", user_id)
            .order("joined_at", desc=True)
            .execute(),
            description="conversation memberships",
        )

        conversation_ids = []
        for membership in memberships:
            conversation_id = membership.get("conversation_id")
            if not isinstance(conversation_id, str):
                raise RuntimeError("Invalid conversation membership.")
            conversation_ids.append(conversation_id)

        if not conversation_ids:
            return []

        hidden_rows = self._rows(
            self.client.rpc(
                "nowv_get_hidden_conversation_ids",
                {"p_user_id": user_id},
            ).execute(),
            description="hidden conversations",
        )
        hidden_ids = {
            self._uuid(
                item.get("conversation_id"),
                description="hidden conversation ID",
            )
            for item in hidden_rows
        }
        conversation_ids = [
            item for item in conversation_ids if item not in hidden_ids
        ][:limit]
        if not conversation_ids:
            return []

        status_rows = self._rows(
            self.client.rpc(
                "nowv_get_conversation_status",
                {"p_user_id": user_id},
            ).execute(),
            description="conversation status",
        )
        status_by_id = {}
        for status in status_rows:
            status_conversation_id = self._uuid(
                status.get("conversation_id"),
                description="status conversation ID",
            )
            other_user_id = status.get("other_user_id")
            unread_count = status.get("unread_count")
            is_online = status.get("is_online")
            if (
                not isinstance(other_user_id, str)
                or type(unread_count) is not int
                or unread_count < 0
                or type(is_online) is not bool
            ):
                raise RuntimeError(
                    "Supabase returned an invalid conversation status."
                )
            status_by_id[status_conversation_id] = {
                "other_user_id": other_user_id,
                "unread_count": unread_count,
                "is_online": is_online,
            }

        conversations = self._rows(
            self.client.table(self.CONVERSATIONS_TABLE)
            .select(self.CONVERSATION_FIELDS)
            .in_("conversation_id", conversation_ids)
            .execute(),
            description="conversation list",
        )

        other_user_ids = set()
        conversation_by_id = {}

        for conversation in conversations:
            conversation_id = conversation.get("conversation_id")
            low = conversation.get("direct_user_low")
            high = conversation.get("direct_user_high")

            if (
                not isinstance(conversation_id, str)
                or not isinstance(low, str)
                or not isinstance(high, str)
            ):
                raise RuntimeError("Invalid conversation record.")

            # Defensively verify that this conversation belongs to the caller.
            if user_id not in (low, high):
                continue

            other_user_ids.add(high if low == user_id else low)
            conversation_by_id[conversation_id] = conversation

        if not other_user_ids:
            return []

        profiles = self._rows(
            self.client.table(self.USERS_TABLE)
            .select(self.USER_FIELDS)
            .in_("nowv_id", list(other_user_ids))
            .execute(),
            description="conversation user profiles",
        )
        profile_by_id = {
            profile.get("nowv_id"): profile for profile in profiles
        }

        results = []
        for conversation_id in conversation_ids:
            conversation = conversation_by_id.get(conversation_id)
            if conversation is None:
                continue

            low = conversation["direct_user_low"]
            high = conversation["direct_user_high"]
            other_user_id = high if low == user_id else low
            profile = profile_by_id.get(other_user_id)

            if profile is None:
                continue

            status = status_by_id.get(conversation_id)
            if status is None or status["other_user_id"] != other_user_id:
                raise RuntimeError(
                    "Supabase returned an incomplete conversation status."
                )
            results.append({
                "conversation_id": conversation_id,
                "created_at": conversation.get("created_at"),
                "updated_at": conversation.get("updated_at"),
                "unread_count": status["unread_count"],
                "other_user": {
                    **profile,
                    "is_online": status["is_online"],
                },
            })

        return results

    def mark_conversation_read(
        self,
        *,
        conversation_id: str,
        user_id: str,
    ) -> bool:
        response = self.client.rpc(
            "nowv_mark_conversation_read",
            {
                "p_user_id": user_id,
                "p_conversation_id": conversation_id,
            },
        ).execute()
        result = self._data(response)
        if type(result) is not bool:
            raise RuntimeError(
                "Supabase returned an invalid read-marker result."
            )
        return result

    def record_presence(self, *, user_id: str) -> None:
        response = self.client.rpc(
            "nowv_record_presence",
            {"p_user_id": user_id},
        ).execute()
        # The SQL function returns VOID; RPC completion confirms success.
        self._data(response)

    def set_typing_status(
        self,
        *,
        conversation_id: str,
        user_id: str,
        is_typing: bool,
    ) -> None:
        response = self.client.rpc(
            "nowv_set_conversation_typing",
            {
                "p_conversation_id": conversation_id,
                "p_user_id": user_id,
                "p_is_typing": is_typing,
            },
        ).execute()
        self._data(response)

    def is_peer_typing(
        self,
        *,
        conversation_id: str,
        user_id: str,
    ) -> bool:
        response = self.client.rpc(
            "nowv_is_peer_typing",
            {
                "p_conversation_id": conversation_id,
                "p_user_id": user_id,
            },
        ).execute()
        result = self._data(response)
        if type(result) is not bool:
            raise RuntimeError("Supabase returned an invalid typing status.")
        return result

    @staticmethod
    def _private_storage_path(value: Any, conversation_id: str) -> str | None:
        """Validate that a private object path stays inside its conversation."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise RuntimeError("Supabase returned an invalid private storage path.")
        parts = value.split("/")
        if (
            not value.startswith(f"{conversation_id}/")
            or len(parts) < 2
            or any(part in {"", ".", ".."} for part in parts)
        ):
            raise RuntimeError("Supabase returned an invalid private storage path.")
        return value

    def edit_text_message(
        self,
        *,
        user_id: str,
        conversation_id: str,
        message_id: str,
        body: str,
    ) -> dict:
        """Edit the caller's text message through the ownership-checking RPC."""
        expected_conversation_id = self._uuid(
            conversation_id, description="conversation ID"
        )
        expected_message_id = self._uuid(message_id, description="message ID")
        result = self._data(
            self._execute_action_rpc("nowv_edit_text_message", {
                    "p_user_id": user_id,
                    "p_conversation_id": expected_conversation_id,
                    "p_message_id": expected_message_id,
                    "p_body": body,
                })
        )
        if not isinstance(result, dict) or not isinstance(result.get("message"), dict):
            raise RuntimeError("Supabase returned an invalid edited message result.")

        message = dict(result["message"])
        returned_message_id = self._uuid(
            message.get("message_id"), description="edited message ID"
        )
        returned_conversation_id = self._uuid(
            message.get("conversation_id"), description="edited conversation ID"
        )
        if (
            returned_message_id != expected_message_id
            or returned_conversation_id != expected_conversation_id
            or message.get("sender_id") != user_id
            or message.get("message_type") != "text"
            or not isinstance(message.get("body"), str)
        ):
            raise RuntimeError("Supabase returned an invalid edited message result.")
        message["message_id"] = returned_message_id
        message["conversation_id"] = returned_conversation_id
        message["edited_at"] = self._timestamp(
            message.get("edited_at"), description="edited timestamp"
        )

        previous_audio_path = self._private_storage_path(
            result.get("previous_translated_text_audio_storage_path"),
            expected_conversation_id,
        )
        # Private object paths must remain inside the repository/service boundary.
        for field in (
            "audio_storage_path",
            "translated_audio_storage_path",
            "translated_text_audio_storage_path",
            "attachment_storage_path",
        ):
            message.pop(field, None)
        return {
            "message": message,
            "previous_translated_text_audio_storage_path": previous_audio_path,
        }

    def hide_message_for_me(
        self, *, user_id: str, conversation_id: str, message_id: str
    ) -> bool:
        result = self._data(self._execute_action_rpc(
            "nowv_hide_message_for_me",
            {
                "p_user_id": user_id,
                "p_conversation_id": self._uuid(
                    conversation_id, description="conversation ID"
                ),
                "p_message_id": self._uuid(
                    message_id, description="message ID"
                ),
            },
        ))
        if type(result) is not bool:
            raise RuntimeError("Invalid message visibility result.")
        return result

    def hide_conversation_for_me(
        self, *, user_id: str, conversation_id: str
    ) -> bool:
        result = self._data(self._execute_action_rpc(
            "nowv_hide_conversation_for_me",
            {
                "p_user_id": user_id,
                "p_conversation_id": self._uuid(
                    conversation_id, description="conversation ID"
                ),
            },
        ))
        if type(result) is not bool:
            raise RuntimeError("Invalid conversation visibility result.")
        return result

    def delete_message(
        self,
        *,
        user_id: str,
        conversation_id: str,
        message_id: str,
    ) -> dict:
        """Soft-delete the caller's message and return private paths for cleanup."""
        expected_conversation_id = self._uuid(
            conversation_id, description="conversation ID"
        )
        expected_message_id = self._uuid(message_id, description="message ID")
        result = self._data(
            self._execute_action_rpc("nowv_delete_message", {
                    "p_user_id": user_id,
                    "p_conversation_id": expected_conversation_id,
                    "p_message_id": expected_message_id,
                })
        )
        if not isinstance(result, dict):
            raise RuntimeError("Supabase returned an invalid deleted message result.")
        returned_message_id = self._uuid(
            result.get("message_id"), description="deleted message ID"
        )
        if returned_message_id != expected_message_id:
            raise RuntimeError("Supabase returned an invalid deleted message result.")

        validated = {
            "message_id": returned_message_id,
            "deleted_at": self._timestamp(
                result.get("deleted_at"), description="deleted timestamp"
            ),
        }
        for field in (
            "audio_storage_path",
            "translated_audio_storage_path",
            "translated_text_audio_storage_path",
            "attachment_storage_path",
        ):
            validated[field] = self._private_storage_path(
                result.get(field), expected_conversation_id
            )
        return validated

    def add_message_reaction(
        self,
        *,
        user_id: str,
        conversation_id: str,
        message_id: str,
        emoji: str,
    ) -> dict | None:
        """Add a reaction; return None when the unique reaction already exists."""
        expected_conversation_id = self._uuid(
            conversation_id, description="conversation ID"
        )
        expected_message_id = self._uuid(message_id, description="message ID")
        rows = self._rows(
            self._execute_action_rpc("nowv_add_message_reaction", {
                    "p_user_id": user_id,
                    "p_conversation_id": expected_conversation_id,
                    "p_message_id": expected_message_id,
                    "p_emoji": emoji,
                }),
            description="message reaction",
        )
        if not rows:
            return None
        if len(rows) != 1:
            raise RuntimeError("Supabase returned an invalid message reaction result.")
        reaction = dict(rows[0])
        reaction_id = self._uuid(
            reaction.get("reaction_id"), description="reaction ID"
        )
        returned_conversation_id = self._uuid(
            reaction.get("conversation_id"), description="reaction conversation ID"
        )
        returned_message_id = self._uuid(
            reaction.get("message_id"), description="reaction message ID"
        )
        if (
            returned_conversation_id != expected_conversation_id
            or returned_message_id != expected_message_id
            or reaction.get("user_id") != user_id
            or reaction.get("emoji") != emoji
        ):
            raise RuntimeError("Supabase returned an invalid message reaction result.")
        reaction["reaction_id"] = reaction_id
        reaction["conversation_id"] = returned_conversation_id
        reaction["message_id"] = returned_message_id
        reaction["created_at"] = self._timestamp(
            reaction.get("created_at"), description="reaction timestamp"
        )
        return reaction

    def remove_message_reaction(
        self,
        *,
        user_id: str,
        conversation_id: str,
        message_id: str,
        emoji: str,
    ) -> bool:
        """Remove only the caller's matching reaction through the RPC."""
        expected_conversation_id = self._uuid(
            conversation_id, description="conversation ID"
        )
        expected_message_id = self._uuid(message_id, description="message ID")
        result = self._data(
            self._execute_action_rpc("nowv_remove_message_reaction", {
                    "p_user_id": user_id,
                    "p_conversation_id": expected_conversation_id,
                    "p_message_id": expected_message_id,
                    "p_emoji": emoji,
                })
        )
        if type(result) is not bool:
            raise RuntimeError("Supabase returned an invalid reaction-removal result.")
        return result

    def create_message(
        self,
        *,
        conversation_id: str,
        sender_id: str,
        body: str,
        reply_to_message_id: str | None = None,
        forwarded_from_message_id: str | None = None,
    ) -> dict:
        """Insert a message using the server-derived sender identity."""
        payload = {
            "conversation_id": conversation_id,
            "sender_id": sender_id,
            "body": body,
        }
        if reply_to_message_id is not None:
            payload["reply_to_message_id"] = self._uuid(
                reply_to_message_id, description="reply message ID"
            )
        if forwarded_from_message_id is not None:
            payload["forwarded_from_message_id"] = self._uuid(
                forwarded_from_message_id,
                description="forwarded message ID",
            )
        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .insert(payload)
            .select(self.MESSAGE_FIELDS)
            .execute(),
            description="created message",
        )

        if len(data) != 1:
            raise RuntimeError(
                "Supabase did not confirm message creation."
            )

        message = data[0]
        message["message_id"] = self._uuid(
            message.get("message_id"),
            description="message ID",
        )
        message["conversation_id"] = self._uuid(
            message.get("conversation_id"),
            description="conversation ID",
        )
        return message

    def create_product_share_message(
        self,
        *,
        conversation_id: str,
        sender_id: str,
        snapshot: dict,
    ) -> dict:
        """Persist a server-generated product snapshot as a distinct message."""
        if not isinstance(snapshot, dict):
            raise ValueError("Invalid product share snapshot.")

        payload = {
            "conversation_id": conversation_id,
            "sender_id": sender_id,
            "body": "Product shared",
            "message_type": "product",
            "shared_product_snapshot": snapshot,
        }
        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .insert(payload)
            .select(self.MESSAGE_FIELDS)
            .execute(),
            description="created product share message",
        )

        if len(data) != 1:
            raise RuntimeError(
                "Supabase did not confirm product share creation."
            )

        message = data[0]
        message["message_id"] = self._uuid(
            message.get("message_id"),
            description="message ID",
        )
        message["conversation_id"] = self._uuid(
            message.get("conversation_id"),
            description="conversation ID",
        )
        return message

    def get_message_for_reply(
        self, *, conversation_id: str, message_id: str
    ) -> dict | None:
        """Fetch a non-deleted message in the specified conversation."""
        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .select(self.MESSAGE_FIELDS)
            .eq("conversation_id", conversation_id)
            .eq("message_id", message_id)
            .is_("deleted_at", "null")
            .limit(1)
            .execute(),
            description="reply source message",
        )
        if not data:
            return None
        if len(data) != 1:
            raise RuntimeError("Supabase returned an invalid reply source.")
        message = data[0]
        message["message_id"] = self._uuid(
            message.get("message_id"), description="message ID"
        )
        message["conversation_id"] = self._uuid(
            message.get("conversation_id"), description="conversation ID"
        )
        return message

    def get_message_for_forward(self, *, message_id: str) -> dict | None:
        """Fetch a non-deleted text message that can be forwarded."""
        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .select(self.MESSAGE_FIELDS)
            .eq("message_id", message_id)
            .eq("message_type", "text")
            .is_("deleted_at", "null")
            .limit(1)
            .execute(),
            description="forward source message",
        )
        if not data:
            return None
        if len(data) != 1:
            raise RuntimeError("Supabase returned an invalid forward source.")
        message = data[0]
        message["message_id"] = self._uuid(
            message.get("message_id"), description="message ID"
        )
        message["conversation_id"] = self._uuid(
            message.get("conversation_id"), description="conversation ID"
        )
        return message

    def get_text_message(
        self, *, conversation_id: str, message_id: str
    ) -> dict | None:
        """Fetch a text message for authorized translated-audio playback."""
        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .select(
                self.MESSAGE_FIELDS
                + ",translated_text_audio_storage_path,translated_text_audio_mime_type"
            )
            .eq("conversation_id", conversation_id)
            .eq("message_id", message_id)
            .eq("message_type", "text")
            .is_("deleted_at", "null")
            .limit(1)
            .execute(),
            description="text message",
        )
        if not data:
            return None
        if len(data) != 1:
            raise RuntimeError("Supabase returned an invalid text message.")

        message = data[0]
        message["message_id"] = self._uuid(
            message.get("message_id"), description="message ID"
        )
        message["conversation_id"] = self._uuid(
            message.get("conversation_id"), description="conversation ID"
        )

        available = message.get("translated_text_audio_available")
        audio_path = message.get("translated_text_audio_storage_path")
        audio_mime = message.get("translated_text_audio_mime_type")

        if type(available) is not bool:
            raise RuntimeError("Supabase returned invalid text audio metadata.")

        if available:
            if (
                not isinstance(audio_path, str)
                or not audio_path.startswith(f"{message['conversation_id']}/")
                or ".." in audio_path.split("/")
                or audio_mime not in ("audio/wav", "audio/mpeg")
            ):
                raise RuntimeError("Supabase returned invalid text audio metadata.")
        elif audio_path is not None or audio_mime is not None:
            raise RuntimeError("Supabase returned inconsistent text audio metadata.")

        return message

    def update_text_message_translated_audio(
        self,
        *,
        conversation_id: str,
        message_id: str,
        storage_path: str,
        mime_type: str = "audio/wav",
    ) -> dict:
        """Persist private synthesized audio for a translated text message."""
        if (
            not isinstance(storage_path, str)
            or not storage_path.startswith(f"{conversation_id}/")
            or ".." in storage_path.split("/")
            or mime_type not in ("audio/wav", "audio/mpeg")
        ):
            raise ValueError("Invalid translated text audio metadata.")

        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .update({
                "translated_text_audio_storage_path": storage_path,
                "translated_text_audio_mime_type": mime_type,
                "translated_text_audio_available": True,
            })
            .eq("conversation_id", conversation_id)
            .eq("message_id", message_id)
            .eq("message_type", "text")
            .select(
                self.MESSAGE_FIELDS
                + ",translated_text_audio_storage_path,translated_text_audio_mime_type"
            )
            .execute(),
            description="translated text audio",
        )
        if len(data) != 1:
            raise RuntimeError(
                "Supabase did not confirm translated text audio."
            )
        return data[0]

    def update_message_translation(
        self,
        *,
        conversation_id: str,
        message_id: str,
        translated_text: str,
        source_language: str,
        target_language: str,
    ) -> dict:
        """Store translation separately; never replace the original body."""
        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .update({
                "translated_text": translated_text,
                "source_language": source_language,
                "target_language": target_language,
            })
            .eq("conversation_id", conversation_id)
            .eq("message_id", message_id)
            .eq("message_type", "text")
            .select(self.MESSAGE_FIELDS)
            .execute(),
            description="translated message",
        )
        if len(data) != 1:
            raise RuntimeError("Supabase did not confirm message translation.")
        return data[0]

    def create_attachment_message(
        self,
        *,
        conversation_id: str,
        sender_id: str,
        storage_path: str,
        mime_type: str,
        filename: str,
        size_bytes: int,
        kind: str,
        caption: str | None = None,
    ) -> dict:
        """Persist attachment metadata without returning its private path."""
        allowed_types = {
            "photo": {
                "image/jpeg", "image/png", "image/webp", "image/gif",
            },
            "video": {
                "video/mp4", "video/quicktime", "video/webm",
            },
            "document": {
                "application/pdf", "text/plain", "text/csv",
                "application/msword",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "application/vnd.ms-excel",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "application/vnd.ms-powerpoint",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            },
        }
        if (
            not isinstance(storage_path, str)
            or not storage_path.startswith(f"{conversation_id}/")
            or ".." in storage_path.split("/")
            or storage_path.startswith("/")
        ):
            raise ValueError("Invalid attachment storage path.")
        if kind not in allowed_types or mime_type not in allowed_types[kind]:
            raise ValueError("Invalid attachment type.")
        if (
            not isinstance(filename, str)
            or not filename.strip()
            or len(filename) > 180
            or "/" in filename
            or "\\" in filename
            or any(ord(char) < 32 or ord(char) == 127 for char in filename)
        ):
            raise ValueError("Invalid attachment filename.")
        extension_mime_types = {
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "png": "image/png",
            "webp": "image/webp",
            "gif": "image/gif",
            "mp4": "video/mp4",
            "mov": "video/quicktime",
            "webm": "video/webm",
            "pdf": "application/pdf",
            "txt": "text/plain",
            "csv": "text/csv",
            "doc": "application/msword",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "xls": "application/vnd.ms-excel",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "ppt": "application/vnd.ms-powerpoint",
            "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        }
        extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if extension_mime_types.get(extension) != mime_type:
            raise ValueError("Attachment filename and MIME type do not match.")

        if type(size_bytes) is not int or not 1 <= size_bytes <= 50 * 1024 * 1024:
            raise ValueError("Invalid attachment size.")
        if caption is not None and (
            not isinstance(caption, str) or len(caption) > 2000
        ):
            raise ValueError("Invalid attachment caption.")

        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .insert({
                "conversation_id": conversation_id,
                "sender_id": sender_id,
                "body": "Attachment",
                "message_type": "attachment",
                "attachment_storage_path": storage_path,
                "attachment_mime_type": mime_type,
                "attachment_filename": filename,
                "attachment_size_bytes": size_bytes,
                "attachment_kind": kind,
                "attachment_caption": caption,
            })
            .select(self.MESSAGE_FIELDS)
            .execute(),
            description="created attachment message",
        )
        if len(data) != 1:
            raise RuntimeError(
                "Supabase did not confirm attachment message creation."
            )
        message = data[0]
        message["message_id"] = self._uuid(
            message.get("message_id"), description="message ID"
        )
        message["conversation_id"] = self._uuid(
            message.get("conversation_id"), description="conversation ID"
        )
        return message

    def update_attachment_message_translation(
        self,
        *,
        conversation_id: str,
        message_id: str,
        translated_text: str,
        source_language: str,
        target_language: str,
        transcription: str | None = None,
        transcription_language: str | None = None,
    ) -> dict:
        """Store attachment translation; add transcription only when supplied."""
        values = {
            "translated_text": translated_text,
            "source_language": source_language,
            "target_language": target_language,
        }
        if transcription is not None:
            values["transcription"] = transcription
            values["transcription_language"] = transcription_language

        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .update(values)
            .eq("conversation_id", conversation_id)
            .eq("message_id", message_id)
            .eq("message_type", "attachment")
            .select(self.MESSAGE_FIELDS)
            .execute(),
            description="translated attachment message",
        )
        if len(data) != 1:
            raise RuntimeError(
                "Supabase did not confirm attachment message translation."
            )
        return data[0]

    def get_attachment_message(
        self, *, conversation_id: str, message_id: str
    ) -> dict | None:
        """Fetch private attachment metadata for authorized download only."""
        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .select(self.PRIVATE_ATTACHMENT_FIELDS)
            .eq("conversation_id", conversation_id)
            .eq("message_id", message_id)
            .eq("message_type", "attachment")
            .is_("deleted_at", "null")
            .limit(1)
            .execute(),
            description="attachment message",
        )
        if not data:
            return None
        if len(data) != 1:
            raise RuntimeError("Supabase returned an invalid attachment message.")

        message = data[0]
        message["message_id"] = self._uuid(
            message.get("message_id"), description="message ID"
        )
        message["conversation_id"] = self._uuid(
            message.get("conversation_id"), description="conversation ID"
        )

        storage_path = message.get("attachment_storage_path")
        filename = message.get("attachment_filename")
        size_bytes = message.get("attachment_size_bytes")
        kind = message.get("attachment_kind")
        mime_type = message.get("attachment_mime_type")

        if (
            not isinstance(storage_path, str)
            or not storage_path.startswith(f"{message['conversation_id']}/")
            or ".." in storage_path.split("/")
            or storage_path.startswith("/")
            or not isinstance(filename, str)
            or not filename.strip()
            or len(filename) > 180
            or "/" in filename
            or "\\" in filename
            or type(size_bytes) is not int
            or not 1 <= size_bytes <= 50 * 1024 * 1024
        ):
            raise RuntimeError(
                "Supabase returned invalid attachment storage metadata."
            )

        extension_mime_types = {
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "png": "image/png",
            "webp": "image/webp",
            "gif": "image/gif",
            "mp4": "video/mp4",
            "mov": "video/quicktime",
            "webm": "video/webm",
            "pdf": "application/pdf",
            "txt": "text/plain",
            "csv": "text/csv",
            "doc": "application/msword",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "xls": "application/vnd.ms-excel",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "ppt": "application/vnd.ms-powerpoint",
            "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        }
        extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if extension_mime_types.get(extension) != mime_type:
            raise RuntimeError("Attachment filename and MIME type do not match.")

        allowed_types = {
            "photo": {"image/jpeg", "image/png", "image/webp", "image/gif"},
            "video": {"video/mp4", "video/quicktime", "video/webm"},
            "document": {
                "application/pdf", "text/plain", "text/csv",
                "application/msword",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "application/vnd.ms-excel",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "application/vnd.ms-powerpoint",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            },
        }
        if kind not in allowed_types or mime_type not in allowed_types[kind]:
            raise RuntimeError(
                "Supabase returned invalid attachment type metadata."
            )
        return message

    def create_voice_message(
        self,
        *,
        conversation_id: str,
        sender_id: str,
        storage_path: str,
        mime_type: str,
        duration_ms: int,
    ) -> dict:
        """Persist voice metadata without returning its private storage path."""
        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .insert({
                "conversation_id": conversation_id,
                "sender_id": sender_id,
                "body": "Voice message",
                "message_type": "voice",
                "audio_storage_path": storage_path,
                "audio_mime_type": mime_type,
                "audio_duration_ms": duration_ms,
            })
            .select(self.MESSAGE_FIELDS)
            .execute(),
            description="created voice message",
        )
        if len(data) != 1:
            raise RuntimeError("Supabase did not confirm voice message creation.")
        message = data[0]
        message["message_id"] = self._uuid(
            message.get("message_id"), description="message ID"
        )
        message["conversation_id"] = self._uuid(
            message.get("conversation_id"), description="conversation ID"
        )
        return message

    def update_voice_message_translation(
        self,
        *,
        conversation_id: str,
        message_id: str,
        transcription: str,
        transcription_language: str,
        translated_text: str,
        source_language: str,
        target_language: str,
    ) -> dict:
        """Store voice transcription and translation without exposing audio."""
        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .update({
                "transcription": transcription,
                "transcription_language": transcription_language,
                "translated_text": translated_text,
                "source_language": source_language,
                "target_language": target_language,
            })
            .eq("conversation_id", conversation_id)
            .eq("message_id", message_id)
            .eq("message_type", "voice")
            .select(self.MESSAGE_FIELDS)
            .execute(),
            description="translated voice message",
        )
        if len(data) != 1:
            raise RuntimeError(
                "Supabase did not confirm voice message translation."
            )
        return data[0]

    def update_voice_message_translated_audio(
        self,
        *,
        conversation_id: str,
        message_id: str,
        storage_path: str,
        mime_type: str = "audio/wav",
    ) -> dict:
        """Persist private translated audio and expose only its availability."""
        if not isinstance(storage_path, str) or not storage_path.startswith(
            f"{conversation_id}/"
        ):
            raise ValueError("Invalid translated audio storage path.")
        if mime_type not in ("audio/wav", "audio/mpeg"):
            raise ValueError("Unsupported translated audio format.")

        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .update({
                "translated_audio_storage_path": storage_path,
                "translated_audio_mime_type": mime_type,
                "translated_audio_available": True,
            })
            .eq("conversation_id", conversation_id)
            .eq("message_id", message_id)
            .eq("message_type", "voice")
            .select(self.MESSAGE_FIELDS)
            .execute(),
            description="translated voice audio",
        )
        if len(data) != 1:
            raise RuntimeError(
                "Supabase did not confirm translated voice audio."
            )
        return data[0]

    def get_voice_message(
        self, *, conversation_id: str, message_id: str
    ) -> dict | None:
        """Fetch private audio metadata for an authorized playback request."""
        data = self._rows(
            self.client.table(self.MESSAGES_TABLE)
            .select(self.PRIVATE_VOICE_FIELDS)
            .eq("conversation_id", conversation_id)
            .eq("message_id", message_id)
            .eq("message_type", "voice")
            .is_("deleted_at", "null")
            .limit(1)
            .execute(),
            description="voice message",
        )
        if not data:
            return None
        if len(data) != 1:
            raise RuntimeError("Supabase returned an invalid voice message.")
        message = data[0]
        message["message_id"] = self._uuid(
            message.get("message_id"), description="message ID"
        )
        message["conversation_id"] = self._uuid(
            message.get("conversation_id"), description="conversation ID"
        )
        if not isinstance(message.get("audio_storage_path"), str):
            raise RuntimeError("Supabase returned invalid voice storage metadata.")
        if message.get("audio_mime_type") not in (
            "audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav"
        ):
            raise RuntimeError("Supabase returned invalid voice MIME metadata.")

        translated_path = message.get("translated_audio_storage_path")
        translated_mime = message.get("translated_audio_mime_type")
        if (translated_path is None) != (translated_mime is None):
            raise RuntimeError(
                "Supabase returned invalid translated audio metadata."
            )
        if translated_path is not None:
            if (
                not isinstance(translated_path, str)
                or not translated_path.startswith(
                    f"{message['conversation_id']}/"
                )
                or translated_mime not in ("audio/wav", "audio/mpeg")
            ):
                raise RuntimeError(
                    "Supabase returned invalid translated audio metadata."
                )
        return message

    @staticmethod
    def _timestamp(value: Any, *, description: str) -> str:
        if not isinstance(value, str):
            raise RuntimeError(
                f"Supabase returned an invalid {description}."
            )
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise RuntimeError(
                f"Supabase returned an invalid {description}."
            ) from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise RuntimeError(
                f"Supabase returned an invalid {description}."
            )
        return value

    def list_incoming_messages(
        self,
        *,
        user_id: str,
        after_created_at: datetime | None = None,
        after_message_id: UUID | None = None,
        limit: int = 100,
    ) -> dict:
        """Return incoming messages across all conversations for one user."""
        if (after_created_at is None) != (after_message_id is None):
            raise ValueError("Both message cursor values must be supplied.")

        response = self.client.rpc(
            "nowv_get_incoming_messages",
            {
                "p_user_id": user_id,
                "p_after_created_at": (
                    after_created_at.isoformat()
                    if after_created_at is not None
                    else None
                ),
                "p_after_message_id": (
                    str(after_message_id)
                    if after_message_id is not None
                    else None
                ),
                "p_limit": limit,
            },
        ).execute()

        result = self._data(response)
        if not isinstance(result, dict):
            raise RuntimeError(
                "Supabase returned an invalid incoming message result."
            )

        server_time = self._timestamp(
            result.get("server_time"),
            description="incoming message server time",
        )
        messages = result.get("messages")
        if not isinstance(messages, list):
            raise RuntimeError(
                "Supabase returned an invalid incoming message list."
            )

        validated_messages = []
        for message in messages:
            if not isinstance(message, dict):
                raise RuntimeError(
                    "Supabase returned an invalid incoming message."
                )

            validated = dict(message)
            validated["message_id"] = self._uuid(
                message.get("message_id"),
                description="incoming message ID",
            )
            validated["conversation_id"] = self._uuid(
                message.get("conversation_id"),
                description="incoming conversation ID",
            )

            offer_id = message.get("marketplace_offer_id")
            if offer_id is not None:
                validated["marketplace_offer_id"] = self._uuid(
                    offer_id,
                    description="incoming marketplace offer ID",
                )

            for field in ("sender_id", "sender_display_name", "body"):
                if not isinstance(message.get(field), str):
                    raise RuntimeError(
                        "Supabase returned an invalid incoming message."
                    )

            validated["created_at"] = self._timestamp(
                message.get("created_at"),
                description="incoming message timestamp",
            )
            validated_messages.append(validated)

        return {
            "server_time": server_time,
            "messages": validated_messages,
        }

    def list_message_updates(
        self,
        *,
        user_id: str,
        conversation_id: str,
        since: datetime,
    ) -> dict:
        """Return visible messages changed since the supplied cursor."""
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("A valid user ID is required.")
        if since.tzinfo is None or since.utcoffset() is None:
            raise ValueError("The message update cursor must include a timezone.")

        response = self.client.rpc(
            "nowv_list_visible_message_updates",
            {
                "p_user_id": user_id,
                "p_conversation_id": self._uuid(
                    conversation_id,
                    description="conversation ID",
                ),
                "p_since": since.isoformat(),
            },
        ).execute()
        data = self._data(response)

        if not isinstance(data, dict):
            raise RuntimeError(
                "Supabase returned an invalid message updates result."
            )

        server_time = self._timestamp(
            data.get("server_time"),
            description="message updates server time",
        )
        rows = data.get("messages")
        if not isinstance(rows, list) or any(
            not isinstance(item, dict) for item in rows
        ):
            raise RuntimeError(
                "Supabase returned an invalid message updates list."
            )

        allowed = set(self.MESSAGE_FIELDS.split(","))
        messages = []
        for row in rows:
            self._uuid(row.get("message_id"), description="message ID")
            self._uuid(
                row.get("conversation_id"),
                description="message conversation ID",
            )
            self._timestamp(
                row.get("created_at"),
                description="message creation time",
            )
            self._timestamp(
                row.get("updated_at"),
                description="message update time",
            )
            messages.append({
                key: value for key, value in row.items() if key in allowed
            })

        return {"server_time": server_time, "messages": messages}

    def list_messages(
        self,
        *,
        user_id: str,
        conversation_id: str,
        offset: int = 0,
        limit: int = 50,
    ) -> list[dict]:
        """Return visible messages, paginated after database-side filtering."""
        rows = self._rows(
            self.client.rpc(
                "nowv_list_visible_messages",
                {
                    "p_user_id": user_id,
                    "p_conversation_id": self._uuid(
                        conversation_id, description="conversation ID"
                    ),
                    "p_offset": offset,
                    "p_limit": limit,
                },
            ).execute(),
            description="message history",
        )
        allowed = set(self.MESSAGE_FIELDS.split(","))
        return [
            {key: value for key, value in row.items() if key in allowed}
            for row in rows
        ]

    def list_message_reply_previews(
        self,
        *,
        user_id: str,
        conversation_id: str,
        message_ids: list[str],
    ) -> list[dict]:
        """Fetch reply targets visible to this participant."""
        if not message_ids:
            return []
        normalized_ids = [
            self._uuid(item, description="reply message ID")
            for item in dict.fromkeys(message_ids)
        ]
        return self._rows(
            self.client.rpc(
                "nowv_list_visible_message_reply_previews",
                {
                    "p_user_id": user_id,
                    "p_conversation_id": self._uuid(
                        conversation_id, description="conversation ID"
                    ),
                    "p_message_ids": normalized_ids,
                },
            ).execute(),
            description="message reply previews",
        )
