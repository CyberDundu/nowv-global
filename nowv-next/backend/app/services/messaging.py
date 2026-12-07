from __future__ import annotations

import logging
import time
import re

from datetime import datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from app.repositories.messaging_errors import (
    RepositoryInvalidInputError,
    RepositoryRecordNotFoundError,
)
from app.services.attachment_storage import (
    AttachmentStorageError,
    AttachmentStorage,
    PrivateAttachmentStorage,
    validate_attachment,
)
from app.services.gemini_service import LANGUAGES, MAX_VIDEO_TRANSLATION_BYTES

from app.services.voice_storage import (
    VoiceStorage,
    PrivateVoiceStorage,
    VoiceStorageError,
    VOICE_MIME_EXTENSIONS,
)


USERNAME_PREFIX_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,23}$")
NOWV_ID_PATTERN = re.compile(r"^NOWV-[A-Z0-9-]{1,35}$")

MESSAGE_MIN_LENGTH = 1
MESSAGE_MAX_LENGTH = 4000
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
MAX_MESSAGE_OFFSET = 10000

logger = logging.getLogger(__name__)


class MessagingError(Exception):
    """Base class for expected messaging errors."""


class InvalidMessagingInputError(MessagingError):
    pass


class RecipientNotFoundError(MessagingError):
    pass


class ConversationNotFoundError(MessagingError):
    """Used for both missing conversations and non-member access."""


class MessagingRepository(Protocol):
    def search_users(
        self, *, current_user_id: str, username_prefix: str, limit: int = 20
    ) -> list[dict]: ...

    def get_user_profile(self, user_id: str) -> dict | None: ...
    def get_conversation(self, conversation_id: str) -> dict | None: ...
    def get_conversation(self, conversation_id: str) -> dict | None: ...

    def create_or_get_direct_conversation(
        self, *, user_id: str, other_user_id: str
    ) -> dict: ...

    def is_conversation_member(
        self, *, conversation_id: str, user_id: str
    ) -> bool: ...

    def list_conversations(
        self, *, user_id: str, limit: int = 50
    ) -> list[dict]: ...

    def get_text_message(
        self, *, conversation_id: str, message_id: str
    ) -> dict | None: ...
    def create_message(
        self, *, conversation_id: str, sender_id: str, body: str,
        reply_to_message_id: str | None = None
    ) -> dict: ...
    def create_product_share_message(
        self,
        *,
        conversation_id: str,
        sender_id: str,
        snapshot: dict,
    ) -> dict: ...

    def get_message_for_reply(
        self, *, conversation_id: str, message_id: str
    ) -> dict | None: ...
    def get_text_message(
        self, *, conversation_id: str, message_id: str
    ) -> dict | None: ...
    def update_text_message_translated_audio(
        self, *, conversation_id: str, message_id: str,
        storage_path: str, mime_type: str = "audio/wav"
    ) -> dict: ...
    def update_message_translation(
        self, *, conversation_id: str, message_id: str,
        translated_text: str, source_language: str, target_language: str
    ) -> dict: ...
    def update_voice_message_translation(
        self, *, conversation_id: str, message_id: str,
        transcription: str, transcription_language: str,
        translated_text: str, source_language: str, target_language: str
    ) -> dict: ...
    def update_message_translation(
        self, *, conversation_id: str, message_id: str,
        translated_text: str, source_language: str, target_language: str
    ) -> dict: ...

    def create_attachment_message(
        self, *, conversation_id: str, sender_id: str, storage_path: str,
        mime_type: str, filename: str, size_bytes: int, kind: str,
        caption: str | None = None,
    ) -> dict: ...
    def update_attachment_message_translation(
        self, *, conversation_id: str, message_id: str,
        translated_text: str, source_language: str, target_language: str,
        transcription: str | None = None,
        transcription_language: str | None = None,
    ) -> dict: ...
    def get_attachment_message(
        self, *, conversation_id: str, message_id: str
    ) -> dict | None: ...

    def edit_text_message(
        self, *, user_id: str, conversation_id: str, message_id: str, body: str
    ) -> dict: ...
    def delete_message(
        self, *, user_id: str, conversation_id: str, message_id: str
    ) -> dict: ...
    def hide_message_for_me(
        self, *, user_id: str, conversation_id: str, message_id: str
    ) -> bool: ...
    def hide_conversation_for_me(
        self, *, user_id: str, conversation_id: str
    ) -> bool: ...
    def add_message_reaction(
        self, *, user_id: str, conversation_id: str, message_id: str, emoji: str
    ) -> dict | None: ...
    def remove_message_reaction(
        self, *, user_id: str, conversation_id: str, message_id: str, emoji: str
    ) -> bool: ...
    def list_messages(
        self, *, user_id: str, conversation_id: str,
        offset: int = 0, limit: int = 50
    ) -> list[dict]: ...
    def list_message_updates(
        self, *, user_id: str, conversation_id: str, since: datetime
    ) -> dict: ...
    def list_message_reply_previews(
        self, *, user_id: str, conversation_id: str,
        message_ids: list[str]
    ) -> list[dict]: ...
    def list_incoming_messages(
        self,
        *,
        user_id: str,
        after_created_at: datetime | None = None,
        after_message_id: UUID | None = None,
        limit: int = 100,
    ) -> dict: ...

    def mark_conversation_read(
        self, *, conversation_id: str, user_id: str
    ) -> bool: ...
    def record_presence(self, *, user_id: str) -> None: ...
    def set_typing_status(
        self, *, conversation_id: str, user_id: str, is_typing: bool
    ) -> None: ...
    def is_peer_typing(
        self, *, conversation_id: str, user_id: str
    ) -> bool: ...


class MessagingService:
    """Authorization and business rules for private text messaging."""

    def __init__(
        self,
        repository: MessagingRepository,
        voice_storage: VoiceStorage | None = None,
        translation_service=None,
        attachment_storage: AttachmentStorage | None = None,
        speech_service=None,
        marketplace_product_service=None,
    ) -> None:
        self.repository = repository
        self.voice_storage = voice_storage or PrivateVoiceStorage()
        self.translation_service = translation_service
        self.attachment_storage = attachment_storage or PrivateAttachmentStorage()
        self.speech_service = speech_service
        self.marketplace_product_service = marketplace_product_service

    @staticmethod
    def _public_profile(user: dict) -> dict:
        """Return only fields intended to be visible to other users."""
        user_id = user.get("nowv_id")
        display_name = user.get("display_name")
        preferred_lang = user.get("preferred_lang")
        username = user.get("username")

        if (
            not isinstance(user_id, str)
            or not isinstance(display_name, str)
            or not isinstance(preferred_lang, str)
            or (username is not None and not isinstance(username, str))
        ):
            raise RuntimeError("Supabase returned an invalid user profile.")

        result = {
            "nowv_id": user_id,
            "username": username,
            "display_name": display_name,
            "preferred_lang": preferred_lang,
        }
        if "is_online" in user:
            is_online = user["is_online"]
            if type(is_online) is not bool:
                raise RuntimeError(
                    "Supabase returned an invalid presence status."
                )
            result["is_online"] = is_online
        return result

    @staticmethod
    def _normalize_user_id(user_id: str) -> str:
        if not isinstance(user_id, str):
            raise InvalidMessagingInputError("Invalid recipient.")
        normalized = user_id.strip().upper()
        if not NOWV_ID_PATTERN.fullmatch(normalized):
            raise InvalidMessagingInputError("Invalid recipient.")
        return normalized

    @staticmethod
    def _normalize_conversation_id(conversation_id: str) -> str:
        if not isinstance(conversation_id, str):
            raise InvalidMessagingInputError("Invalid conversation.")
        try:
            return str(UUID(conversation_id))
        except ValueError:
            raise InvalidMessagingInputError(
                "Invalid conversation."
            ) from None

    @staticmethod
    def _normalize_message_id(message_id: str) -> str:
        if not isinstance(message_id, str):
            raise InvalidMessagingInputError("Invalid message.")
        try:
            return str(UUID(message_id))
        except ValueError:
            raise InvalidMessagingInputError("Invalid message.") from None

    def search_users(
        self,
        *,
        current_user_id: str,
        query: str,
        limit: int = 20,
    ) -> list[dict]:
        if not isinstance(query, str):
            raise InvalidMessagingInputError("Enter a username to search.")

        prefix = query.strip().removeprefix("@").lower()

        if not USERNAME_PREFIX_PATTERN.fullmatch(prefix):
            raise InvalidMessagingInputError(
                "Enter at least two valid username characters."
            )

        if type(limit) is not int or not 1 <= limit <= 20:
            raise InvalidMessagingInputError("Invalid search limit.")

        users = self.repository.search_users(
            current_user_id=current_user_id,
            username_prefix=prefix,
            limit=limit,
        )
        return [self._public_profile(user) for user in users]

    def create_or_get_direct_conversation(
        self,
        *,
        current_user_id: str,
        other_user_id: str,
    ) -> dict:
        recipient_id = self._normalize_user_id(other_user_id)

        if recipient_id == current_user_id:
            raise InvalidMessagingInputError(
                "You cannot start a conversation with yourself."
            )

        recipient = self.repository.get_user_profile(recipient_id)
        if recipient is None:
            raise RecipientNotFoundError

        conversation = self.repository.create_or_get_direct_conversation(
            user_id=current_user_id,
            other_user_id=recipient_id,
        )

        return {
            **conversation,
            "other_user": self._public_profile(recipient),
        }

    def list_conversations(
        self,
        *,
        current_user_id: str,
        limit: int = 50,
    ) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= 50:
            raise InvalidMessagingInputError("Invalid conversation limit.")

        conversations = self.repository.list_conversations(
            user_id=current_user_id,
            limit=limit,
        )

        results = []
        for conversation in conversations:
            other_user = conversation.get("other_user")
            if not isinstance(other_user, dict):
                raise RuntimeError("Invalid conversation profile.")
            unread_count = conversation.get("unread_count")
            if type(unread_count) is not int or unread_count < 0:
                raise RuntimeError("Invalid conversation unread count.")
            results.append({
                **conversation,
                "unread_count": unread_count,
                "other_user": self._public_profile(other_user),
            })
        return results

    def _translate_text_after_save(
        self,
        *,
        message: dict,
        conversation_id: str,
        sender_id: str,
        source_language: str | None,
    ) -> dict:
        """Translate a delivered message without blocking its delivery."""
        if self.translation_service is None:
            return message
        message_id = message.get("message_id")
        try:
            lookup_started = time.perf_counter()
            logger.warning("Text translation: conversation lookup started (message_id=%s)", message_id)
            conversation = self.repository.get_conversation(conversation_id)
            logger.warning("Text translation: conversation lookup finished (found=%s, message_id=%s)", isinstance(conversation, dict), message_id)
            if not isinstance(conversation, dict):
                return message
            low = conversation.get("direct_user_low")
            high = conversation.get("direct_user_high")
            if sender_id == low:
                recipient_id = high
            elif sender_id == high:
                recipient_id = low
            else:
                return message
            logger.warning("Text translation: sender profile lookup started (message_id=%s)", message_id)
            sender = self.repository.get_user_profile(sender_id)
            logger.warning("Text translation: sender profile lookup finished (found=%s, message_id=%s)", isinstance(sender, dict), message_id)
            logger.warning("Text translation: recipient profile lookup started (message_id=%s)", message_id)
            recipient = self.repository.get_user_profile(recipient_id)
            logger.warning("Text translation: recipient profile lookup finished (found=%s, message_id=%s)", isinstance(recipient, dict), message_id)
            if not isinstance(sender, dict) or not isinstance(recipient, dict):
                return message
            logger.info(
                "Text translation database lookups completed in %.1f ms "
                "(message_id=%s)",
                (time.perf_counter() - lookup_started) * 1000,
                message_id,
            )
            source = source_language or sender.get("preferred_lang")
            target = recipient.get("preferred_lang")
            if not isinstance(source, str) or not isinstance(target, str):
                return message

            provider_started = time.perf_counter()
            try:
                translated = self.translation_service.translate_text(
                    message["body"], source, target
                )
            finally:
                logger.info(
                    "Text translation provider call completed in %.1f ms "
                    "(message_id=%s)",
                    (time.perf_counter() - provider_started) * 1000,
                    message_id,
                )
            if not isinstance(translated, str) or not translated.strip():
                return message

            persistence_started = time.perf_counter()
            try:
                translated_message = self.repository.update_message_translation(
                    conversation_id=conversation_id,
                    message_id=message_id,
                    translated_text=translated.strip(),
                    source_language=source,
                    target_language=target,
                )
            finally:
                logger.info(
                    "Text translation persistence completed in %.1f ms "
                    "(message_id=%s)",
                    (time.perf_counter() - persistence_started) * 1000,
                    message_id,
                )
            return translated_message
        except Exception:
            logger.exception("Message translation failed after delivery.")
            return message

    def translate_text_message_after_save(
        self,
        *,
        message: dict,
        conversation_id: str,
        sender_id: str,
        source_language: str | None,
    ) -> dict:
        """Translate a persisted text message after its send response."""
        logger.warning(
            "Text translation background task started (message_id=%s)",
            message.get("message_id"),
        )
        return self._translate_text_after_save(
            message=message,
            conversation_id=conversation_id,
            sender_id=sender_id,
            source_language=source_language,
        )

    @staticmethod
    def _normalize_product_id(product_id: str) -> str:
        if not isinstance(product_id, str):
            raise InvalidMessagingInputError("Invalid product.")
        try:
            return str(UUID(product_id))
        except ValueError:
            raise InvalidMessagingInputError("Invalid product.") from None

    def send_product_share_message(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        product_id: str,
        marketplace_product_service=None,
    ) -> dict:
        """Share an active listing with its verified conversation recipient."""
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        normalized_product_id = self._normalize_product_id(product_id)
        sender_id = self._normalize_user_id(current_user_id)

        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=sender_id,
        ):
            raise ConversationNotFoundError

        conversation = self.repository.get_conversation(
            normalized_conversation_id
        )
        if not isinstance(conversation, dict):
            raise ConversationNotFoundError

        try:
            participant_low = self._normalize_user_id(
                conversation.get("direct_user_low")
            )
            participant_high = self._normalize_user_id(
                conversation.get("direct_user_high")
            )
        except InvalidMessagingInputError:
            raise ConversationNotFoundError from None

        if sender_id == participant_low:
            recipient_id = participant_high
        elif sender_id == participant_high:
            recipient_id = participant_low
        else:
            raise ConversationNotFoundError

        product_service = (
            marketplace_product_service or self.marketplace_product_service
        )
        if product_service is None:
            raise RuntimeError("Marketplace product service is unavailable.")

        from app.services.marketplace_products import (
            MarketplaceProductNotFoundError,
        )

        try:
            product = product_service.get_product(
                product_id=normalized_product_id
            )
        except MarketplaceProductNotFoundError:
            raise InvalidMessagingInputError(
                "This product cannot be shared in this conversation."
            ) from None

        if not isinstance(product, dict):
            raise RuntimeError("Marketplace returned an invalid product.")

        try:
            product_seller_id = self._normalize_user_id(
                product.get("seller_id")
            )
        except InvalidMessagingInputError:
            raise RuntimeError(
                "Marketplace returned an invalid product seller."
            ) from None

        if product_seller_id != recipient_id:
            raise InvalidMessagingInputError(
                "This product cannot be shared in this conversation."
            )

        seller = product.get("seller")
        images = product.get("images")
        price = product.get("price")
        quantity = product.get("available_quantity")
        name = product.get("name")
        currency = product.get("currency")
        availability_status = product.get("availability_status")
        description = product.get("description")

        if (
            not isinstance(seller, dict)
            or not isinstance(images, list)
            or not images
            or not isinstance(name, str)
            or not name.strip()
            or not isinstance(currency, str)
            or not isinstance(availability_status, str)
            or (description is not None and not isinstance(description, str))
            or isinstance(price, bool)
            or not isinstance(price, (str, int, float, Decimal))
            or type(quantity) is not int
            or quantity < 0
        ):
            raise RuntimeError("Marketplace returned an incomplete product.")

        try:
            snapshot_seller_id = self._normalize_user_id(seller.get("user_id"))
        except InvalidMessagingInputError:
            raise RuntimeError(
                "Marketplace returned an invalid seller profile."
            ) from None

        if snapshot_seller_id != product_seller_id:
            raise RuntimeError(
                "Marketplace returned mismatched seller details."
            )

        seller_snapshot = {}
        for field in (
            "user_id",
            "username",
            "display_name",
            "shop_name",
            "shop_description",
            "country",
            "city",
        ):
            value = seller.get(field)
            if value is not None and not isinstance(value, str):
                raise RuntimeError("Marketplace returned invalid seller details.")
            seller_snapshot[field] = (
                product_seller_id if field == "user_id" else value
            )

        image_snapshots = []
        for image in images:
            if not isinstance(image, dict):
                raise RuntimeError("Marketplace returned invalid product images.")

            image_id = image.get("image_id")
            display_order = image.get("display_order")
            alt_text = image.get("alt_text")

            if (
                not isinstance(image_id, str)
                or type(display_order) is not int
                or (alt_text is not None and not isinstance(alt_text, str))
            ):
                raise RuntimeError("Marketplace returned invalid product images.")

            try:
                image_id = str(UUID(image_id))
            except ValueError:
                raise RuntimeError(
                    "Marketplace returned an invalid product image ID."
                ) from None

            image_snapshots.append({
                "image_id": image_id,
                "url": (
                    f"/api/v1/marketplace/products/{normalized_product_id}"
                    f"/images/{image_id}"
                ),
                "alt_text": alt_text,
                "display_order": display_order,
            })

        snapshot = {
            "product_id": normalized_product_id,
            "name": name.strip(),
            "description": description,
            "price": str(price),
            "currency": currency,
            "available_quantity": quantity,
            "availability_status": availability_status,
            "images": image_snapshots,
            "seller": seller_snapshot,
        }

        return self.repository.create_product_share_message(
            conversation_id=normalized_conversation_id,
            sender_id=sender_id,
            snapshot=snapshot,
        )

    def send_message(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        body: str,
        source_language: str | None = None,
        reply_to_message_id: str | None = None,
        forwarded_from_message_id: str | None = None,
    ) -> dict:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        normalized_reply_id = (
            self._normalize_message_id(reply_to_message_id)
            if reply_to_message_id is not None
            else None
        )
        normalized_forward_id = (
            self._normalize_message_id(forwarded_from_message_id)
            if forwarded_from_message_id is not None
            else None
        )

        if not isinstance(body, str):
            raise InvalidMessagingInputError("Enter a message.")

        normalized_body = body.strip()
        if not (
            MESSAGE_MIN_LENGTH
            <= len(normalized_body)
            <= MESSAGE_MAX_LENGTH
        ):
            raise InvalidMessagingInputError(
                "Messages must contain 1–4000 characters."
            )

        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

        if normalized_reply_id is not None and normalized_forward_id is not None:
            raise InvalidMessagingInputError(
                "A message cannot be both a reply and a forward."
            )

        if normalized_reply_id is not None:
            replied_to = self.repository.get_message_for_reply(
                conversation_id=normalized_conversation_id,
                message_id=normalized_reply_id,
            )
            if replied_to is None:
                raise InvalidMessagingInputError(
                    "The message you're replying to is unavailable."
                )

        if normalized_forward_id is not None:
            if normalized_reply_id is not None:
                raise InvalidMessagingInputError(
                    "A message cannot be both a reply and a forward."
                )
            original = self.repository.get_message_for_forward(
                message_id=normalized_forward_id
            )
            if (
                original is None
                or not self.repository.is_conversation_member(
                    conversation_id=original["conversation_id"],
                    user_id=current_user_id,
                )
            ):
                raise InvalidMessagingInputError(
                    "The message you're forwarding is unavailable."
                )
            if original["conversation_id"] == normalized_conversation_id:
                raise InvalidMessagingInputError(
                    "Choose a different conversation to forward this message."
                )
            normalized_body = original["body"]

        # Persist the original before attempting translation.
        create_kwargs = {
            "conversation_id": normalized_conversation_id,
            "sender_id": current_user_id,
            "body": normalized_body,
            "reply_to_message_id": normalized_reply_id,
        }
        if normalized_forward_id is not None:
            create_kwargs["forwarded_from_message_id"] = normalized_forward_id
        return self.repository.create_message(**create_kwargs)

    def _translate_attachment_after_save(
        self,
        *,
        message: dict,
        conversation_id: str,
        sender_id: str,
        source_language: str | None,
        mime_type: str,
        kind: str,
        caption: str | None,
        content: bytes,
    ) -> dict:
        """Translate video speech and captions after the attachment is delivered."""
        if self.translation_service is None:
            return message

        try:
            conversation = self.repository.get_conversation(conversation_id)
            if not isinstance(conversation, dict):
                return message

            low = conversation.get("direct_user_low")
            high = conversation.get("direct_user_high")
            if sender_id == low:
                recipient_id = high
            elif sender_id == high:
                recipient_id = low
            else:
                return message

            sender = self.repository.get_user_profile(sender_id)
            recipient = self.repository.get_user_profile(recipient_id)
            if not isinstance(sender, dict) or not isinstance(recipient, dict):
                return message

            source = source_language or sender.get("preferred_lang")
            target = recipient.get("preferred_lang")
            if (
                not isinstance(source, str)
                or not isinstance(target, str)
                or source not in LANGUAGES
                or target not in LANGUAGES
            ):
                return message

            transcription = ""
            translated_parts = []

            # Video storage permits 50 MB, while automatic Gemini processing
            # is deliberately limited to 20 MB.
            if kind == "video" and len(content) <= MAX_VIDEO_TRANSLATION_BYTES:
                transcribe_video = getattr(
                    self.translation_service,
                    "transcribe_and_translate_video",
                    None,
                )
                if callable(transcribe_video):
                    try:
                        transcript, video_translation = transcribe_video(
                            content, mime_type, source, target
                        )
                        if isinstance(transcript, str):
                            transcription = transcript.strip()
                        if (
                            isinstance(video_translation, str)
                            and video_translation.strip()
                        ):
                            translated_parts.append(video_translation.strip())
                    except Exception:
                        logger.exception(
                            "Video transcription or translation failed."
                        )

            # Caption translation is independent of video transcription.
            if caption:
                try:
                    translated_caption = self.translation_service.translate_text(
                        caption, source, target
                    )
                    if (
                        isinstance(translated_caption, str)
                        and translated_caption.strip()
                    ):
                        translated_parts.append(translated_caption.strip())
                except Exception:
                    logger.exception("Attachment caption translation failed.")

            translated_text = "\n\n".join(translated_parts)
            if not transcription and not translated_text:
                return message

            update = {
                "conversation_id": conversation_id,
                "message_id": message["message_id"],
                "translated_text": translated_text,
                "source_language": source,
                "target_language": target,
            }
            if transcription:
                update["transcription"] = transcription
                update["transcription_language"] = source

            return self.repository.update_attachment_message_translation(**update)

        except Exception:
            logger.exception("Attachment translation failed after delivery.")
            return message

    def send_attachment_message(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        filename: str,
        content: bytes,
        caption: str | None = None,
        source_language: str | None = None,
    ) -> dict:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )

        if caption is not None:
            if not isinstance(caption, str) or len(caption) > 2000:
                raise InvalidMessagingInputError(
                    "Attachment captions must not exceed 2,000 characters."
                )
        normalized_caption = caption.strip() if caption and caption.strip() else None

        if source_language is not None and (
            not isinstance(source_language, str)
            or source_language not in LANGUAGES
        ):
            raise InvalidMessagingInputError("Please select a supported language.")

        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

        try:
            validate_attachment(filename, content)
        except AttachmentStorageError as exc:
            raise InvalidMessagingInputError(str(exc)) from exc

        try:
            storage_path, info = self.attachment_storage.save(
                conversation_id=normalized_conversation_id,
                filename=filename,
                content=content,
            )
        except AttachmentStorageError as exc:
            raise RuntimeError(
                "Attachment storage is temporarily unavailable."
            ) from exc

        try:
            message = self.repository.create_attachment_message(
                conversation_id=normalized_conversation_id,
                sender_id=current_user_id,
                storage_path=storage_path,
                mime_type=info["mime_type"],
                filename=info["filename"],
                size_bytes=info["size_bytes"],
                kind=info["kind"],
                caption=normalized_caption,
            )
        except Exception:
            try:
                self.attachment_storage.delete(storage_path)
            except AttachmentStorageError:
                logger.exception(
                    "Could not clean up an uncommitted attachment."
                )
            raise

        return self._translate_attachment_after_save(
            message=message,
            conversation_id=normalized_conversation_id,
            sender_id=current_user_id,
            source_language=source_language,
            mime_type=info["mime_type"],
            kind=info["kind"],
            caption=normalized_caption,
            content=content,
        )

    def get_attachment(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        message_id: str,
    ) -> tuple[bytes, str, str]:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        try:
            normalized_message_id = str(UUID(message_id))
        except (TypeError, ValueError):
            raise InvalidMessagingInputError("Invalid message.") from None

        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

        message = self.repository.get_attachment_message(
            conversation_id=normalized_conversation_id,
            message_id=normalized_message_id,
        )
        if not isinstance(message, dict):
            raise ConversationNotFoundError

        try:
            content = self.attachment_storage.read(
                message["attachment_storage_path"]
            )
        except AttachmentStorageError as exc:
            raise RuntimeError(
                "Attachment is temporarily unavailable."
            ) from exc

        if len(content) != message["attachment_size_bytes"]:
            raise RuntimeError("Stored attachment failed integrity validation.")

        return (
            content,
            message["attachment_mime_type"],
            message["attachment_filename"],
        )

    def _transcribe_voice_after_save(
        self,
        *,
        message: dict,
        conversation_id: str,
        sender_id: str,
        source_language: str | None,
        mime_type: str,
        content: bytes,
    ) -> dict:
        """Enrich a delivered private voice message with Gemini results."""
        if self.translation_service is None:
            return message

        try:
            conversation = self.repository.get_conversation(conversation_id)
            if not isinstance(conversation, dict):
                return message

            low = conversation.get("direct_user_low")
            high = conversation.get("direct_user_high")
            if sender_id == low:
                recipient_id = high
            elif sender_id == high:
                recipient_id = low
            else:
                return message

            sender = self.repository.get_user_profile(sender_id)
            recipient = self.repository.get_user_profile(recipient_id)
            if not isinstance(sender, dict) or not isinstance(recipient, dict):
                return message

            source = source_language or sender.get("preferred_lang")
            target = recipient.get("preferred_lang")
            if not isinstance(source, str) or not isinstance(target, str):
                return message

            transcription, translated = (
                self.translation_service.transcribe_and_translate(
                    content, mime_type, source, target
                )
            )
            if not isinstance(transcription, str) or not isinstance(translated, str):
                return message
            transcription = transcription.strip()
            translated = translated.strip()
            if not transcription and not translated:
                return message

            enriched_message = self.repository.update_voice_message_translation(
                conversation_id=conversation_id,
                message_id=message["message_id"],
                transcription=transcription,
                transcription_language=source,
                translated_text=translated,
                source_language=source,
                target_language=target,
            )

            return enriched_message
        except Exception:
            # Audio and its message row are already saved. Translation
            # failures must never discard a successfully uploaded voice note.
            logger.exception("Voice message transcription or translation failed.")
            return message

    def transcribe_voice_message_after_save(
        self,
        *,
        message: dict,
        conversation_id: str,
        sender_id: str,
        source_language: str | None,
        mime_type: str,
        content: bytes,
    ) -> dict:
        """Transcribe and translate a voice message after it has been delivered."""
        return self._transcribe_voice_after_save(
            message=message,
            conversation_id=conversation_id,
            sender_id=sender_id,
            source_language=source_language,
            mime_type=mime_type,
            content=content,
        )

    def send_voice_message(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        mime_type: str,
        duration_ms: int,
        content: bytes,
        source_language: str | None = None,
    ) -> dict:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        if mime_type not in VOICE_MIME_EXTENSIONS:
            raise InvalidMessagingInputError("Unsupported audio format.")
        if type(duration_ms) is not int or not 1 <= duration_ms <= 180000:
            raise InvalidMessagingInputError("Voice duration must be 1–180 seconds.")
        if not isinstance(content, bytes) or not 1 <= len(content) <= 10 * 1024 * 1024:
            raise InvalidMessagingInputError("Voice recording size is invalid.")
        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

        try:
            storage_path = self.voice_storage.save(
                conversation_id=normalized_conversation_id,
                mime_type=mime_type,
                content=content,
            )
        except VoiceStorageError as exc:
            raise RuntimeError("Voice recording could not be stored.") from exc

        try:
            message = self.repository.create_voice_message(
                conversation_id=normalized_conversation_id,
                sender_id=current_user_id,
                storage_path=storage_path,
                mime_type=mime_type,
                duration_ms=duration_ms,
            )
        except Exception:
            try:
                self.voice_storage.delete(storage_path)
            except VoiceStorageError:
                pass
            raise

        # Deliver the original recording immediately. Transcription and
        # translation are scheduled separately by the API layer.
        return message

    def get_voice_audio(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        message_id: str,
    ) -> tuple[bytes, str]:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        try:
            normalized_message_id = str(UUID(message_id))
        except (TypeError, ValueError):
            raise InvalidMessagingInputError("Invalid message.") from None

        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

        message = self.repository.get_voice_message(
            conversation_id=normalized_conversation_id,
            message_id=normalized_message_id,
        )
        if message is None:
            raise ConversationNotFoundError

        try:
            content = self.voice_storage.read(message["audio_storage_path"])
        except VoiceStorageError as exc:
            raise RuntimeError("Voice recording is unavailable.") from exc
        return content, message["audio_mime_type"]

    def _generate_translated_text_audio(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        message_id: str,
    ) -> dict:
        """Generate and privately cache speech for a translated text message."""
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        try:
            normalized_message_id = str(UUID(message_id))
        except (TypeError, ValueError):
            raise InvalidMessagingInputError("Invalid message.") from None

        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

        message = self.repository.get_text_message(
            conversation_id=normalized_conversation_id,
            message_id=normalized_message_id,
        )
        if not isinstance(message, dict):
            raise ConversationNotFoundError

        if message.get("translated_text_audio_available") is True:
            return message

        translated = message.get("translated_text")
        language = message.get("target_language")
        if (
            not isinstance(translated, str)
            or not translated.strip()
            or not isinstance(language, str)
            or language not in LANGUAGES
        ):
            raise ConversationNotFoundError

        if self.speech_service is None:
            raise RuntimeError("Translated speech generation is unavailable.")

        audio = self.speech_service.synthesize(translated, language)
        storage_path = self.voice_storage.save(
            conversation_id=normalized_conversation_id,
            mime_type="audio/mpeg",
            content=audio,
        )
        try:
            return self.repository.update_text_message_translated_audio(
                conversation_id=normalized_conversation_id,
                message_id=normalized_message_id,
                storage_path=storage_path,
                mime_type="audio/mpeg",
            )
        except Exception:
            try:
                self.voice_storage.delete(storage_path)
            except Exception:
                logger.exception("Could not clean up uncached translated text audio.")
            raise

    def prepare_translated_text_audio(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        message_id: str,
    ) -> None:
        """Prepare translated speech after the text response is delivered."""
        try:
            self._generate_translated_text_audio(
                current_user_id=current_user_id,
                conversation_id=conversation_id,
                message_id=message_id,
            )
        except Exception:
            logger.exception(
                "Background translated-text audio preparation failed."
            )

    def get_translated_text_audio(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        message_id: str,
    ) -> tuple[bytes, str]:
        """Return cached WAV audio, generating it on first request if needed."""
        message = self._generate_translated_text_audio(
            current_user_id=current_user_id,
            conversation_id=conversation_id,
            message_id=message_id,
        )

        storage_path = message.get("translated_text_audio_storage_path")
        mime_type = message.get("translated_text_audio_mime_type")
        if (
            message.get("translated_text_audio_available") is not True
            or not isinstance(storage_path, str)
            or mime_type not in ("audio/wav", "audio/mpeg")
        ):
            raise RuntimeError("Translated text audio is unavailable.")

        try:
            content = self.voice_storage.read(storage_path)
        except VoiceStorageError as exc:
            raise RuntimeError(
                "Translated text audio is temporarily unavailable."
            ) from exc

        return content, mime_type

    def get_translated_voice_audio(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        message_id: str,
    ) -> tuple[bytes, str]:
        """Return cached translated voice audio, generating MP3 on first playback."""
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        try:
            normalized_message_id = str(UUID(message_id))
        except (TypeError, ValueError):
            raise InvalidMessagingInputError("Invalid message.") from None

        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

        message = self.repository.get_voice_message(
            conversation_id=normalized_conversation_id,
            message_id=normalized_message_id,
        )
        if message is None:
            raise ConversationNotFoundError

        storage_path = message.get("translated_audio_storage_path")
        mime_type = message.get("translated_audio_mime_type")

        if not storage_path:
            translated = message.get("translated_text")
            language = message.get("target_language")
            if (
                not isinstance(translated, str)
                or not translated.strip()
                or not isinstance(language, str)
                or language not in LANGUAGES
            ):
                raise ConversationNotFoundError
            if self.speech_service is None:
                raise RuntimeError(
                    "Translated speech generation is unavailable."
                )

            audio = self.speech_service.synthesize(translated, language)
            storage_path = self.voice_storage.save(
                conversation_id=normalized_conversation_id,
                mime_type="audio/mpeg",
                content=audio,
            )
            try:
                updated = self.repository.update_voice_message_translated_audio(
                    conversation_id=normalized_conversation_id,
                    message_id=normalized_message_id,
                    storage_path=storage_path,
                    mime_type="audio/mpeg",
                )
                mime_type = (
                    updated.get("translated_audio_mime_type", "audio/mpeg")
                    if isinstance(updated, dict)
                    else "audio/mpeg"
                )
            except Exception:
                try:
                    self.voice_storage.delete(storage_path)
                except Exception:
                    logger.exception(
                        "Could not clean up uncached translated voice audio."
                    )
                raise

        if mime_type not in ("audio/wav", "audio/mpeg"):
            raise RuntimeError(
                "Translated voice audio has an unsupported format."
            )
        try:
            content = self.voice_storage.read(storage_path)
        except VoiceStorageError as exc:
            raise RuntimeError(
                "Translated voice audio is unavailable."
            ) from exc
        return content, mime_type

    @staticmethod
    def _validate_reaction_emoji(emoji: str) -> str:
        if (
            not isinstance(emoji, str)
            or emoji != emoji.strip()
            or not 1 <= len(emoji) <= 16
        ):
            raise InvalidMessagingInputError("Choose a valid emoji reaction.")
        return emoji

    def _cleanup_message_storage(self, result: dict) -> None:
        """Best-effort removal of private objects after a committed DB action."""
        attachment_path = result.get("attachment_storage_path")
        if attachment_path is not None:
            try:
                self.attachment_storage.delete(attachment_path)
            except AttachmentStorageError:
                logger.warning(
                    "Private attachment cleanup failed after message deletion."
                )

        voice_paths = {
            result.get("audio_storage_path"),
            result.get("translated_audio_storage_path"),
            result.get("translated_text_audio_storage_path"),
        }
        voice_paths.discard(None)
        for storage_path in voice_paths:
            try:
                self.voice_storage.delete(storage_path)
            except VoiceStorageError:
                logger.warning(
                    "Private voice-audio cleanup failed after a message action."
                )

    def edit_text_message(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        message_id: str,
        body: str,
    ) -> dict:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        normalized_message_id = self._normalize_message_id(message_id)
        if not isinstance(body, str):
            raise InvalidMessagingInputError("Enter a message.")
        normalized_body = body.strip()
        if not MESSAGE_MIN_LENGTH <= len(normalized_body) <= MESSAGE_MAX_LENGTH:
            raise InvalidMessagingInputError(
                "Messages must contain 1–4000 characters."
            )
        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

        try:
            result = self.repository.edit_text_message(
                user_id=current_user_id,
                conversation_id=normalized_conversation_id,
                message_id=normalized_message_id,
                body=normalized_body,
            )
        except RepositoryRecordNotFoundError as exc:
            raise ConversationNotFoundError from exc
        except RepositoryInvalidInputError as exc:
            raise InvalidMessagingInputError("Invalid message edit.") from exc
        previous_audio_path = result.get(
            "previous_translated_text_audio_storage_path"
        )
        if previous_audio_path is not None:
            try:
                self.voice_storage.delete(previous_audio_path)
            except VoiceStorageError:
                # The edit is already committed; stale cache cleanup must not
                # make the client believe the edit failed.
                logger.warning(
                    "Obsolete translated text audio cleanup failed after message edit."
                )
        return result["message"]

    def delete_message(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        message_id: str,
    ) -> dict:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        normalized_message_id = self._normalize_message_id(message_id)
        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

        try:
            result = self.repository.delete_message(
                user_id=current_user_id,
                conversation_id=normalized_conversation_id,
                message_id=normalized_message_id,
            )
        except RepositoryRecordNotFoundError as exc:
            raise ConversationNotFoundError from exc
        except RepositoryInvalidInputError as exc:
            raise InvalidMessagingInputError("Invalid message deletion.") from exc
        self._cleanup_message_storage(result)
        # Never expose internal storage paths to the API caller.
        return {
            "message_id": result["message_id"],
            "deleted_at": result["deleted_at"],
        }

    def hide_message_for_me(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        message_id: str,
    ) -> bool:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        normalized_message_id = self._normalize_message_id(message_id)
        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError
        try:
            hidden = self.repository.hide_message_for_me(
                user_id=current_user_id,
                conversation_id=normalized_conversation_id,
                message_id=normalized_message_id,
            )
        except RepositoryRecordNotFoundError as exc:
            raise ConversationNotFoundError from exc
        except RepositoryInvalidInputError as exc:
            raise InvalidMessagingInputError("Invalid message visibility action.") from exc
        if hidden is not True:
            raise RuntimeError("Message visibility update was not confirmed.")
        return True

    def hide_conversation_for_me(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
    ) -> bool:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError
        try:
            hidden = self.repository.hide_conversation_for_me(
                user_id=current_user_id,
                conversation_id=normalized_conversation_id,
            )
        except RepositoryRecordNotFoundError as exc:
            raise ConversationNotFoundError from exc
        except RepositoryInvalidInputError as exc:
            raise InvalidMessagingInputError("Invalid conversation visibility action.") from exc
        if hidden is not True:
            raise RuntimeError("Conversation visibility update was not confirmed.")
        return True

    def add_message_reaction(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        message_id: str,
        emoji: str,
    ) -> dict | None:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        normalized_message_id = self._normalize_message_id(message_id)
        normalized_emoji = self._validate_reaction_emoji(emoji)
        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError
        try:
            return self.repository.add_message_reaction(
                user_id=current_user_id,
                conversation_id=normalized_conversation_id,
                message_id=normalized_message_id,
                emoji=normalized_emoji,
            )
        except RepositoryRecordNotFoundError as exc:
            raise ConversationNotFoundError from exc
        except RepositoryInvalidInputError as exc:
            raise InvalidMessagingInputError("Invalid message reaction.") from exc

    def remove_message_reaction(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        message_id: str,
        emoji: str,
    ) -> bool:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        normalized_message_id = self._normalize_message_id(message_id)
        normalized_emoji = self._validate_reaction_emoji(emoji)
        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError
        try:
            return self.repository.remove_message_reaction(
                user_id=current_user_id,
                conversation_id=normalized_conversation_id,
                message_id=normalized_message_id,
                emoji=normalized_emoji,
            )
        except RepositoryRecordNotFoundError as exc:
            raise ConversationNotFoundError from exc
        except RepositoryInvalidInputError as exc:
            raise InvalidMessagingInputError("Invalid message reaction.") from exc

    def list_messages(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        offset: int = 0,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> list[dict]:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )

        if (
            type(offset) is not int
            or not 0 <= offset <= MAX_MESSAGE_OFFSET
            or type(limit) is not int
            or not 1 <= limit <= MAX_PAGE_SIZE
        ):
            raise InvalidMessagingInputError("Invalid message page.")

        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

        messages = self.repository.list_messages(
            user_id=current_user_id,
            conversation_id=normalized_conversation_id,
            offset=offset,
            limit=limit,
        )
        # The repository returns newest first; serialize in chronological order.
        return self._serialize_visible_messages(
            current_user_id=current_user_id,
            conversation_id=normalized_conversation_id,
            messages=messages,
            newest_first=True,
        )

    def _serialize_visible_messages(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        messages: list[dict],
        newest_first: bool,
    ) -> list[dict]:
        reply_ids = list(dict.fromkeys(
            message["reply_to_message_id"]
            for message in messages
            if (
                message.get("deleted_at") is None
                and message.get("reply_to_message_id") is not None
            )
        ))
        reply_sources = {}
        if reply_ids:
            reply_sources = {
                item["message_id"]: item
                for item in self.repository.list_message_reply_previews(
                    user_id=current_user_id,
                    conversation_id=conversation_id,
                    message_ids=reply_ids,
                )
            }

        ordered = reversed(messages) if newest_first else messages
        serialized = []
        for message in ordered:
            if message.get("deleted_at") is not None:
                serialized.append({
                    "message_id": message.get("message_id"),
                    "conversation_id": message.get("conversation_id"),
                    "sender_id": message.get("sender_id"),
                    "body": "This message was deleted",
                    "created_at": message.get("created_at"),
                    "message_type": "text",
                    "deleted_at": message.get("deleted_at"),
                })
            else:
                result = dict(message)
                reply_id = result.get("reply_to_message_id")
                if reply_id is not None:
                    original = reply_sources.get(reply_id)
                    if original is None:
                        result["reply_preview"] = {"available": False}
                    else:
                        result["reply_preview"] = {
                            "available": True,
                            "message_id": original["message_id"],
                            "sender_id": original["sender_id"],
                            "body": original.get("body"),
                            "message_type": original["message_type"],
                        }
                serialized.append(result)
        return serialized

    def list_message_updates(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        since: datetime,
    ) -> dict:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        if (
            not isinstance(since, datetime)
            or since.tzinfo is None
            or since.utcoffset() is None
        ):
            raise InvalidMessagingInputError(
                "Invalid message update cursor."
            )

        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

        result = self.repository.list_message_updates(
            user_id=current_user_id,
            conversation_id=normalized_conversation_id,
            since=since,
        )
        return {
            "server_time": result["server_time"],
            "messages": self._serialize_visible_messages(
                current_user_id=current_user_id,
                conversation_id=normalized_conversation_id,
                messages=result["messages"],
                newest_first=False,
            ),
        }

    def list_incoming_messages(
        self,
        *,
        current_user_id: str,
        after_created_at: datetime | None = None,
        after_message_id: UUID | None = None,
    ) -> dict:
        if (after_created_at is None) != (after_message_id is None):
            raise InvalidMessagingInputError(
                "Both incoming message cursor values are required."
            )

        if after_created_at is not None:
            if (
                not isinstance(after_created_at, datetime)
                or after_created_at.tzinfo is None
                or after_created_at.utcoffset() is None
                or not isinstance(after_message_id, UUID)
            ):
                raise InvalidMessagingInputError(
                    "Invalid incoming message cursor."
                )

        return self.repository.list_incoming_messages(
            user_id=current_user_id,
            after_created_at=after_created_at,
            after_message_id=after_message_id,
            limit=MAX_PAGE_SIZE,
        )

    def mark_conversation_read(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
    ) -> None:
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError
        if not self.repository.mark_conversation_read(
            conversation_id=normalized_conversation_id,
            user_id=current_user_id,
        ):
            raise ConversationNotFoundError

    def record_presence(self, *, current_user_id: str) -> None:
        self.repository.record_presence(user_id=current_user_id)

    def set_typing_status(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
        is_typing: bool,
    ) -> None:
        normalized_user_id = self._normalize_user_id(current_user_id)
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )
        if type(is_typing) is not bool:
            raise InvalidMessagingInputError("Invalid typing status.")

        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=normalized_user_id,
        ):
            raise ConversationNotFoundError

        self.repository.set_typing_status(
            conversation_id=normalized_conversation_id,
            user_id=normalized_user_id,
            is_typing=is_typing,
        )

    def get_peer_typing_status(
        self,
        *,
        current_user_id: str,
        conversation_id: str,
    ) -> bool:
        normalized_user_id = self._normalize_user_id(current_user_id)
        normalized_conversation_id = self._normalize_conversation_id(
            conversation_id
        )

        if not self.repository.is_conversation_member(
            conversation_id=normalized_conversation_id,
            user_id=normalized_user_id,
        ):
            raise ConversationNotFoundError

        return self.repository.is_peer_typing(
            conversation_id=normalized_conversation_id,
            user_id=normalized_user_id,
        )
