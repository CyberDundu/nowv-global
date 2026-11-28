import pytest
from app.services.messaging import (
    ConversationNotFoundError,
    MessagingService,
)

USER_ID = "NOWV-SENDER001"
RECIPIENT_ID = "NOWV-RECIP001"
CONVERSATION_ID = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
AUDIO = b"private voice recording"
MESSAGE_ID = "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901"
VALID_WAV = b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 36


class FakeVoiceStorage:
    def __init__(self):
        self.save_calls = []
        self.delete_calls = []
        self.read_calls = []
        self.audio_content = VALID_WAV

    def save(self, *, conversation_id, mime_type, content):
        self.save_calls.append({
            "conversation_id": conversation_id,
            "mime_type": mime_type,
            "content": content,
        })
        extension = {
            "audio/wav": "wav",
            "audio/mpeg": "mp3",
            "audio/webm": "webm",
        }.get(mime_type, "bin")
        return f"{conversation_id}/voice-note.{extension}"

    def read(self, storage_path):
        self.read_calls.append(storage_path)
        return self.audio_content

    def delete(self, storage_path):
        self.delete_calls.append(storage_path)


class FakeVoiceRepository:
    def __init__(self, *, is_member=True):
        self.is_member = is_member
        self.profiles = {
            USER_ID: {"preferred_lang": "Hausa"},
            RECIPIENT_ID: {"preferred_lang": "Mandarin Chinese"},
        }
        self.conversation = {
            "direct_user_low": USER_ID,
            "direct_user_high": RECIPIENT_ID,
        }
        self.created_message = None
        self.create_calls = []
        self.translation_calls = []

    def is_conversation_member(self, *, conversation_id, user_id):
        return self.is_member and (
            conversation_id == CONVERSATION_ID and user_id == USER_ID
        )

    def get_conversation(self, conversation_id):
        if conversation_id != CONVERSATION_ID:
            return None
        return self.conversation

    def get_user_profile(self, user_id):
        return self.profiles.get(user_id)

    def create_voice_message(
        self,
        *,
        conversation_id,
        sender_id,
        storage_path,
        mime_type,
        duration_ms,
    ):
        self.create_calls.append({
            "conversation_id": conversation_id,
            "sender_id": sender_id,
            "storage_path": storage_path,
            "mime_type": mime_type,
            "duration_ms": duration_ms,
        })
        self.created_message = {
            "message_id": MESSAGE_ID,
            "conversation_id": conversation_id,
            "sender_id": sender_id,
            "body": "Voice message",
            "message_type": "voice",
            "audio_duration_ms": duration_ms,
            "audio_storage_path": storage_path,
            "audio_mime_type": mime_type,
        }
        return self.created_message.copy()

    def update_voice_message_translation(
        self,
        *,
        conversation_id,
        message_id,
        transcription,
        transcription_language,
        translated_text,
        source_language,
        target_language,
    ):
        update = {
            "conversation_id": conversation_id,
            "message_id": message_id,
            "transcription": transcription,
            "transcription_language": transcription_language,
            "translated_text": translated_text,
            "source_language": source_language,
            "target_language": target_language,
        }
        self.translation_calls.append(update)
        self.created_message.update({
            key: value
            for key, value in update.items()
            if key not in {"conversation_id", "message_id"}
        })
        public_message = self.created_message.copy()
        public_message.pop("audio_storage_path", None)
        return public_message

    def update_voice_message_translated_audio(
        self, *, conversation_id, message_id, storage_path, mime_type
    ):
        self.created_message.update({
            "translated_audio_storage_path": storage_path,
            "translated_audio_mime_type": mime_type,
            "translated_audio_available": True,
        })
        return self.created_message.copy()

    def get_voice_message(self, *, conversation_id, message_id):
        if (
            conversation_id != CONVERSATION_ID
            or message_id != MESSAGE_ID
            or self.created_message is None
        ):
            return None
        return self.created_message.copy()


class FakeVoiceTranslator:
    def __init__(
        self, result=None, error=None, speech_audio=None, speech_error=None
    ):
        self.result = result or ("Hello, how are you?", "你好，你好吗？")
        self.error = error
        self.speech_audio = speech_audio
        self.speech_error = speech_error
        self.calls = []
        self.speech_calls = []

    def transcribe_and_translate(
        self, audio_bytes, mime_type, source_language, target_language
    ):
        self.calls.append({
            "audio_bytes": audio_bytes,
            "mime_type": mime_type,
            "source_language": source_language,
            "target_language": target_language,
        })
        if self.error:
            raise self.error
        return self.result

    def synthesize_speech(self, text, language):
        self.speech_calls.append((text, language))
        if self.speech_error:
            raise self.speech_error
        return self.speech_audio



class FakeSpeechService:
    def __init__(self, audio=b"generated mp3 audio", error=None):
        self.audio = audio
        self.error = error
        self.calls = []

    def synthesize(self, text, language):
        self.calls.append((text, language))
        if self.error:
            raise self.error
        return self.audio


def make_service(*, is_member=True, translator=None):
    repository = FakeVoiceRepository(is_member=is_member)
    storage = FakeVoiceStorage()
    translator = translator or FakeVoiceTranslator()
    service = MessagingService(
        repository,
        voice_storage=storage,
        translation_service=translator,
    )
    return service, repository, storage, translator


def send_voice(service, *, source_language=None):
    message = service.send_voice_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        mime_type="audio/webm",
        duration_ms=4200,
        content=AUDIO,
        source_language=source_language,
    )
    return service.transcribe_voice_message_after_save(
        message=message,
        conversation_id=CONVERSATION_ID,
        sender_id=USER_ID,
        source_language=source_language,
        mime_type="audio/webm",
        content=AUDIO,
    )


def test_voice_upload_returns_before_transcription():
    service, repository, storage, translator = make_service()

    result = service.send_voice_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        mime_type="audio/webm",
        duration_ms=4200,
        content=AUDIO,
    )

    assert result["message_type"] == "voice"
    assert result["body"] == "Voice message"
    assert "transcription" not in result
    assert "translated_text" not in result
    assert len(repository.create_calls) == 1
    assert storage.save_calls[0]["content"] == AUDIO
    assert translator.calls == []


def test_voice_message_is_transcribed_and_translated_for_recipient():
    service, repository, storage, translator = make_service()

    result = send_voice(service)

    assert storage.save_calls == [{
        "conversation_id": CONVERSATION_ID,
        "mime_type": "audio/webm",
        "content": AUDIO,
    }]
    assert repository.create_calls[0]["sender_id"] == USER_ID
    assert translator.calls == [{
        "audio_bytes": AUDIO,
        "mime_type": "audio/webm",
        "source_language": "Hausa",
        "target_language": "Mandarin Chinese",
    }]
    assert result["body"] == "Voice message"
    assert result["message_type"] == "voice"
    assert result["transcription"] == "Hello, how are you?"
    assert result["transcription_language"] == "Hausa"
    assert result["translated_text"] == "你好，你好吗？"
    assert result["source_language"] == "Hausa"
    assert result["target_language"] == "Mandarin Chinese"
    assert "audio_storage_path" not in result
    assert storage.delete_calls == []


def test_voice_message_respects_explicit_source_language():
    service, _, _, translator = make_service()

    send_voice(service, source_language="English")

    assert translator.calls[0]["source_language"] == "English"
    assert translator.calls[0]["target_language"] == "Mandarin Chinese"


def test_voice_message_remains_delivered_when_gemini_fails():
    service, repository, storage, translator = make_service(
        translator=FakeVoiceTranslator(error=RuntimeError("Gemini unavailable"))
    )

    result = send_voice(service)

    assert result["message_type"] == "voice"
    assert result["body"] == "Voice message"
    assert "transcription" not in result
    assert "translated_text" not in result
    assert len(repository.create_calls) == 1
    assert repository.translation_calls == []
    assert storage.save_calls[0]["content"] == AUDIO
    assert storage.delete_calls == []
    assert len(translator.calls) == 1


def test_non_member_cannot_upload_or_trigger_voice_translation():
    service, repository, storage, translator = make_service(is_member=False)

    try:
        send_voice(service)
    except ConversationNotFoundError:
        pass
    else:
        raise AssertionError("Expected membership authorization to fail.")

    assert storage.save_calls == []
    assert repository.create_calls == []
    assert translator.calls == []




def test_translated_voice_text_uses_device_speech_without_synthesis():
    translator = FakeVoiceTranslator(speech_audio=VALID_WAV)
    service, repository, storage, translator = make_service(
        translator=translator
    )

    result = send_voice(service)

    assert result["message_type"] == "voice"
    assert result["transcription"] == "Hello, how are you?"
    assert result["translated_text"] == "你好，你好吗？"
    assert translator.speech_calls == []
    assert len(storage.save_calls) == 1
    assert storage.save_calls[0]["content"] == AUDIO
    assert not repository.created_message.get("translated_audio_available")
    assert not result.get("translated_audio_available")
    assert storage.read_calls == []


def test_voice_translation_does_not_depend_on_speech_synthesis():
    translator = FakeVoiceTranslator(
        speech_error=RuntimeError("TTS unavailable")
    )
    service, repository, storage, translator = make_service(
        translator=translator
    )

    result = send_voice(service)

    assert result["translated_text"] == "你好，你好吗？"
    assert result["transcription"] == "Hello, how are you?"
    assert translator.speech_calls == []
    assert not repository.created_message.get("translated_audio_available")
    assert len(storage.save_calls) == 1
    assert storage.save_calls[0]["mime_type"] == "audio/webm"


def test_translated_voice_audio_generates_and_caches_mp3_on_first_playback():
    service, repository, storage, _ = make_service()
    speech = FakeSpeechService(audio=b"translated voice mp3")
    service.speech_service = speech
    storage.audio_content = b"translated voice mp3"

    send_voice(service)

    content, mime_type = service.get_translated_voice_audio(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    )

    assert content == b"translated voice mp3"
    assert mime_type == "audio/mpeg"
    assert speech.calls == [("你好，你好吗？", "Mandarin Chinese")]
    assert storage.save_calls[-1] == {
        "conversation_id": CONVERSATION_ID,
        "mime_type": "audio/mpeg",
        "content": b"translated voice mp3",
    }
    assert repository.created_message["translated_audio_available"] is True
    assert repository.created_message["translated_audio_mime_type"] == "audio/mpeg"



def test_non_member_cannot_play_translated_voice_audio():
    translator = FakeVoiceTranslator(speech_audio=VALID_WAV)
    service, repository, _, _ = make_service(
        is_member=True, translator=translator
    )
    send_voice(service)
    repository.is_member = False

    try:
        service.get_translated_voice_audio(
            current_user_id=RECIPIENT_ID,
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
        )
    except ConversationNotFoundError:
        pass
    else:
        raise AssertionError("Expected membership authorization to fail.")


class FakeTextAudioRepository(FakeVoiceRepository):
    def __init__(self, *, is_member=True, target_language="Hausa",
                 translated_text="Sannu"):
        super().__init__(is_member=is_member)
        self.text_message = {
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "message_type": "text",
            "translated_text": translated_text,
            "target_language": target_language,
            "translated_text_audio_available": False,
            "translated_text_audio_storage_path": None,
            "translated_text_audio_mime_type": None,
        }
        self.text_audio_update_calls = []

    def get_text_message(self, *, conversation_id, message_id):
        if conversation_id != CONVERSATION_ID or message_id != MESSAGE_ID:
            return None
        return self.text_message.copy()

    def update_text_message_translated_audio(
        self, *, conversation_id, message_id, storage_path, mime_type="audio/wav"
    ):
        self.text_audio_update_calls.append({
            "conversation_id": conversation_id,
            "message_id": message_id,
            "storage_path": storage_path,
            "mime_type": mime_type,
        })
        self.text_message.update({
            "translated_text_audio_storage_path": storage_path,
            "translated_text_audio_mime_type": mime_type,
            "translated_text_audio_available": True,
        })
        return self.text_message.copy()


@pytest.mark.parametrize(
    ("language", "translated_text"),
    [
        ("Hausa", "Sannu"),
        ("Arabic", "مرحبا"),
    ],
)
def test_translated_text_audio_generates_and_caches_mp3(
    language, translated_text
):
    repository = FakeTextAudioRepository(
        target_language=language,
        translated_text=translated_text,
    )
    storage = FakeVoiceStorage()
    storage.audio_content = b"generated mp3 audio"
    translator = FakeVoiceTranslator()
    speech = FakeSpeechService()

    service = MessagingService(
        repository,
        voice_storage=storage,
        translation_service=translator,
        speech_service=speech,
    )

    content, mime_type = service.get_translated_text_audio(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    )

    assert content == b"generated mp3 audio"
    assert mime_type == "audio/mpeg"
    assert speech.calls == [(translated_text, language)]
    assert storage.save_calls == [{
        "conversation_id": CONVERSATION_ID,
        "mime_type": "audio/mpeg",
        "content": b"generated mp3 audio",
    }]
    assert repository.text_audio_update_calls[0]["mime_type"] == "audio/mpeg"
    assert repository.text_message["translated_text_audio_available"] is True
    assert translator.speech_calls == []



def test_non_member_cannot_prepare_or_play_translated_text_audio():
    repository = FakeTextAudioRepository(is_member=False)
    storage = FakeVoiceStorage()
    translator = FakeVoiceTranslator(speech_audio=VALID_WAV)
    service = MessagingService(
        repository,
        voice_storage=storage,
        translation_service=translator,
    )

    with pytest.raises(ConversationNotFoundError):
        service.get_translated_text_audio(
            current_user_id=RECIPIENT_ID,
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
        )

    service.prepare_translated_text_audio(
        current_user_id=RECIPIENT_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    )

    assert translator.speech_calls == []
    assert storage.save_calls == []
    assert repository.text_audio_update_calls == []
