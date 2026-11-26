import pytest

from app.services.attachment_storage import validate_attachment
from app.services.gemini_service import MAX_VIDEO_TRANSLATION_BYTES
from app.services.messaging import (
    ConversationNotFoundError,
    InvalidMessagingInputError,
    MessagingService,
)

USER_ID = "NOWV-SENDER001"
RECIPIENT_ID = "NOWV-RECIP001"
CONVERSATION_ID = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
MESSAGE_ID = "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901"
PHOTO = b"\xff\xd8\xff" + b"\x00" * 32
VIDEO = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 32


class FakeAttachmentStorage:
    def __init__(self):
        self.save_calls = []
        self.delete_calls = []
        self.read_calls = []
        self.content = PHOTO

    def save(self, *, conversation_id, filename, content):
        info = validate_attachment(filename, content)
        path = f"{conversation_id}/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa{filename[filename.rfind('.'):]}"
        self.save_calls.append({
            "conversation_id": conversation_id,
            "filename": filename,
            "content": content,
            "storage_path": path,
        })
        self.content = content
        return path, info

    def delete(self, storage_path):
        self.delete_calls.append(storage_path)

    def read(self, storage_path):
        self.read_calls.append(storage_path)
        return self.content


class FakeAttachmentRepository:
    def __init__(self, *, is_member=True, create_error=None):
        self.is_member = is_member
        self.create_error = create_error
        self.profiles = {
            USER_ID: {"preferred_lang": "English"},
            RECIPIENT_ID: {"preferred_lang": "French"},
        }
        self.conversation = {
            "direct_user_low": USER_ID,
            "direct_user_high": RECIPIENT_ID,
        }
        self.create_calls = []
        self.translation_calls = []
        self.created_message = None
        self.download_message = None

    def is_conversation_member(self, *, conversation_id, user_id):
        return (
            self.is_member
            and conversation_id == CONVERSATION_ID
            and user_id in {USER_ID, RECIPIENT_ID}
        )

    def get_conversation(self, conversation_id):
        return self.conversation if conversation_id == CONVERSATION_ID else None

    def get_user_profile(self, user_id):
        return self.profiles.get(user_id)

    def create_attachment_message(self, **kwargs):
        self.create_calls.append(kwargs)
        if self.create_error:
            raise self.create_error
        self.created_message = {
            "message_id": MESSAGE_ID,
            "conversation_id": kwargs["conversation_id"],
            "sender_id": kwargs["sender_id"],
            "body": "Attachment",
            "message_type": "attachment",
            "attachment_filename": kwargs["filename"],
            "attachment_mime_type": kwargs["mime_type"],
            "attachment_size_bytes": kwargs["size_bytes"],
            "attachment_kind": kwargs["kind"],
            "attachment_caption": kwargs["caption"],
        }
        return self.created_message.copy()

    def update_attachment_message_translation(self, **kwargs):
        self.translation_calls.append(kwargs)
        self.created_message.update({
            key: value for key, value in kwargs.items()
            if key != "message_id" and key != "conversation_id"
        })
        return self.created_message.copy()

    def get_attachment_message(self, *, conversation_id, message_id):
        if (
            conversation_id != CONVERSATION_ID
            or message_id != MESSAGE_ID
        ):
            return None
        return self.download_message


class FakeAttachmentTranslator:
    def __init__(
        self,
        *,
        video_result=("Spoken words", "Paroles traduites"),
        text_result="Légende traduite",
        video_error=None,
        text_error=None,
    ):
        self.video_result = video_result
        self.text_result = text_result
        self.video_error = video_error
        self.text_error = text_error
        self.video_calls = []
        self.text_calls = []

    def transcribe_and_translate_video(
        self, content, mime_type, source_language, target_language
    ):
        self.video_calls.append((
            content, mime_type, source_language, target_language
        ))
        if self.video_error:
            raise self.video_error
        return self.video_result

    def translate_text(self, text, source_language, target_language):
        self.text_calls.append((text, source_language, target_language))
        if self.text_error:
            raise self.text_error
        return self.text_result


def make_service(*, is_member=True, translator=None, create_error=None):
    repository = FakeAttachmentRepository(
        is_member=is_member,
        create_error=create_error,
    )
    storage = FakeAttachmentStorage()
    translator = translator or FakeAttachmentTranslator()
    service = MessagingService(
        repository,
        translation_service=translator,
        attachment_storage=storage,
    )
    return service, repository, storage, translator


def send(service, *, filename="photo.jpg", content=PHOTO, caption=None):
    return service.send_attachment_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        filename=filename,
        content=content,
        caption=caption,
    )


def test_photo_caption_is_translated_after_original_is_saved():
    service, repository, storage, translator = make_service()

    result = send(service, caption="A sample product")

    assert result["message_type"] == "attachment"
    assert result["attachment_filename"] == "photo.jpg"
    assert len(storage.save_calls) == 1
    assert len(repository.create_calls) == 1
    assert translator.text_calls == [
        ("A sample product", "English", "French")
    ]
    assert translator.video_calls == []
    assert repository.translation_calls == [{
        "conversation_id": CONVERSATION_ID,
        "message_id": MESSAGE_ID,
        "translated_text": "Légende traduite",
        "source_language": "English",
        "target_language": "French",
    }]
    assert storage.delete_calls == []


def test_video_transcription_and_caption_translation_are_combined():
    service, repository, _, translator = make_service()

    result = send(
        service,
        filename="clip.mp4",
        content=VIDEO,
        caption="Product demonstration",
    )

    assert translator.video_calls == [(
        VIDEO, "video/mp4", "English", "French"
    )]
    assert translator.text_calls == [
        ("Product demonstration", "English", "French")
    ]
    update = repository.translation_calls[0]
    assert update["transcription"] == "Spoken words"
    assert update["transcription_language"] == "English"
    assert update["translated_text"] == (
        "Paroles traduites\n\nLégende traduite"
    )
    assert result["translated_text"] == update["translated_text"]


def test_large_video_skips_video_translation_but_translates_caption():
    service, _, _, translator = make_service()
    large_video = (
        b"\x00\x00\x00\x18ftypisom"
        + b"\x00" * (MAX_VIDEO_TRANSLATION_BYTES + 1)
    )

    result = send(
        service,
        filename="large.mp4",
        content=large_video,
        caption="Please see the attached video",
    )

    assert result["message_type"] == "attachment"
    assert translator.video_calls == []
    assert translator.text_calls == [
        ("Please see the attached video", "English", "French")
    ]


def test_gemini_failure_does_not_undo_saved_attachment():
    translator = FakeAttachmentTranslator(
        video_error=RuntimeError("Gemini unavailable"),
        text_error=RuntimeError("Gemini unavailable"),
    )
    service, repository, storage, _ = make_service(translator=translator)

    result = send(
        service,
        filename="clip.mp4",
        content=VIDEO,
        caption="A caption",
    )

    assert result["message_type"] == "attachment"
    assert result["body"] == "Attachment"
    assert len(repository.create_calls) == 1
    assert repository.translation_calls == []
    assert storage.delete_calls == []


def test_database_failure_cleans_up_saved_attachment():
    service, repository, storage, _ = make_service(
        create_error=RuntimeError("Database unavailable")
    )

    with pytest.raises(RuntimeError, match="Database unavailable"):
        send(service, caption="Caption")

    assert len(storage.save_calls) == 1
    assert storage.delete_calls == [
        storage.save_calls[0]["storage_path"]
    ]
    assert repository.translation_calls == []


def test_non_member_cannot_upload_or_trigger_storage():
    service, repository, storage, translator = make_service(is_member=False)

    with pytest.raises(ConversationNotFoundError):
        send(service, caption="Caption")

    assert storage.save_calls == []
    assert repository.create_calls == []
    assert translator.text_calls == []


def test_invalid_attachment_is_rejected_before_storage():
    service, _, storage, _ = make_service()

    with pytest.raises(InvalidMessagingInputError):
        send(service, filename="photo.jpg", content=b"not a JPEG")

    assert storage.save_calls == []


def test_download_requires_membership_and_returns_private_file():
    service, repository, storage, _ = make_service()
    storage_path = (
        f"{CONVERSATION_ID}/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa.jpg"
    )
    repository.download_message = {
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "attachment_storage_path": storage_path,
        "attachment_mime_type": "image/jpeg",
        "attachment_filename": "photo.jpg",
        "attachment_size_bytes": len(PHOTO),
        "attachment_kind": "photo",
        "message_type": "attachment",
    }
    storage.content = PHOTO

    content, mime_type, filename = service.get_attachment(
        current_user_id=RECIPIENT_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    )

    assert content == PHOTO
    assert mime_type == "image/jpeg"
    assert filename == "photo.jpg"
    assert storage.read_calls == [storage_path]


def test_non_member_cannot_download_attachment():
    service, _, storage, _ = make_service(is_member=False)

    with pytest.raises(ConversationNotFoundError):
        service.get_attachment(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
        )

    assert storage.read_calls == []
