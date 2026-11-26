from __future__ import annotations

from uuid import uuid4

import pytest

from app.services.calls import (
    CallForbiddenError,
    CallStateConflictError,
    InvalidCallInputError,
    CallsService,
)


CALL_ID = str(uuid4())
CONVERSATION_ID = str(uuid4())
CALLER = "caller-user"
CALLEE = "callee-user"
OUTSIDER = "outsider-user"


class FakeCallsRepository:
    def __init__(self):
        self.members = {CALLER, CALLEE}
        self.call = {
            "call_id": CALL_ID,
            "conversation_id": CONVERSATION_ID,
            "caller_id": CALLER,
            "callee_id": CALLEE,
            "status": "ringing",
        }
        self.created = None
        self.transitioned = None
        self.sent = None
        self.signals = []
        self.incoming_calls = []

    def is_conversation_member(self, *, conversation_id, user_id):
        return (
            conversation_id == CONVERSATION_ID
            and user_id in self.members
        )

    def create_call(self, **kwargs):
        self.created = kwargs
        return {"call_id": CALL_ID, "status": "ringing"}

    def get_call(self, call_id):
        return self.call if call_id == CALL_ID else None

    def list_incoming_calls(self, *, callee_id, limit):
        self.incoming_calls.append({
            "callee_id": callee_id,
            "limit": limit,
        })
        return []

    def transition_call(self, *, call_id, actor_id, action):
        self.transitioned = (call_id, actor_id, action)
        return {"succeeded": True, "status": "accepted"}

    def send_signal(self, **kwargs):
        self.sent = kwargs
        return 12

    def list_signals(self, **kwargs):
        self.signals.append(kwargs)
        return []


@pytest.fixture
def repository():
    return FakeCallsRepository()


@pytest.fixture
def service(repository):
    return CallsService(repository)


def test_create_call_checks_both_conversation_members(service, repository):
    result = service.create_call(
        conversation_id=CONVERSATION_ID,
        caller_id=CALLER,
        callee_id=CALLEE,
    )

    assert result["call_id"] == CALL_ID
    assert repository.created == {
        "conversation_id": CONVERSATION_ID,
        "caller_id": CALLER,
        "callee_id": CALLEE,
    }


def test_create_call_rejects_non_member(service, repository):
    repository.members.remove(CALLEE)

    with pytest.raises(CallForbiddenError):
        service.create_call(
            conversation_id=CONVERSATION_ID,
            caller_id=CALLER,
            callee_id=CALLEE,
        )

    assert repository.created is None


def test_create_call_rejects_self_call(service):
    with pytest.raises(InvalidCallInputError):
        service.create_call(
            conversation_id=CONVERSATION_ID,
            caller_id=CALLER,
            callee_id=CALLER,
        )


def test_create_call_rejects_invalid_conversation_id(service):
    with pytest.raises(InvalidCallInputError):
        service.create_call(
            conversation_id="not-a-uuid",
            caller_id=CALLER,
            callee_id=CALLEE,
        )


def test_list_incoming_calls_uses_callee_and_bounded_limit(
    service,
    repository,
):
    result = service.list_incoming_calls(
        callee_id=CALLEE,
        limit=8,
    )

    assert result == []
    assert repository.incoming_calls == [{
        "callee_id": CALLEE,
        "limit": 8,
    }]


@pytest.mark.parametrize("limit", [0, -1, 21, True, "20"])
def test_list_incoming_calls_rejects_invalid_limit(
    service,
    repository,
    limit,
):
    with pytest.raises(InvalidCallInputError):
        service.list_incoming_calls(
            callee_id=CALLEE,
            limit=limit,
        )

    assert repository.incoming_calls == []


def test_only_callee_can_accept(service, repository):
    with pytest.raises(CallForbiddenError):
        service.transition_call(
            call_id=CALL_ID,
            actor_id=CALLER,
            action="accept",
        )

    assert repository.transitioned is None


def test_only_caller_can_cancel(service):
    with pytest.raises(CallForbiddenError):
        service.transition_call(
            call_id=CALL_ID,
            actor_id=CALLEE,
            action="cancel",
        )


def test_end_requires_accepted_call(service, repository):
    with pytest.raises(CallStateConflictError):
        service.transition_call(
            call_id=CALL_ID,
            actor_id=CALLER,
            action="end",
        )

    assert repository.transitioned is None


def test_valid_callee_acceptance_reaches_repository(service, repository):
    result = service.transition_call(
        call_id=CALL_ID,
        actor_id=CALLEE,
        action="accept",
    )

    assert result == {"succeeded": True, "status": "accepted"}
    assert repository.transitioned == (CALL_ID, CALLEE, "accept")


def test_non_participant_cannot_read_call(service):
    with pytest.raises(CallForbiddenError):
        service.get_call(call_id=CALL_ID, user_id=OUTSIDER)


def test_offer_must_come_from_caller_while_ringing(service, repository):
    with pytest.raises(CallStateConflictError):
        service.send_signal(
            call_id=CALL_ID,
            sender_id=CALLEE,
            signal_type="offer",
            payload={"sdp": "valid-sdp"},
        )

    assert repository.sent is None


def test_valid_offer_reaches_repository(service, repository):
    result = service.send_signal(
        call_id=CALL_ID,
        sender_id=CALLER,
        signal_type="offer",
        payload={"sdp": "valid-sdp"},
    )

    assert result == 12
    assert repository.sent["signal_type"] == "offer"


def test_answer_requires_accepted_call(service, repository):
    repository.call["status"] = "ringing"

    with pytest.raises(CallStateConflictError):
        service.send_signal(
            call_id=CALL_ID,
            sender_id=CALLEE,
            signal_type="answer",
            payload={"sdp": "valid-sdp"},
        )

    assert repository.sent is None


@pytest.mark.parametrize(
    ("signal_type", "payload"),
    [
        ("offer", {}),
        ("answer", {"sdp": ""}),
        ("ice_candidate", {}),
        ("ice_candidate", {"candidate": ""}),
        ("unknown", {"sdp": "valid"}),
        ("offer", {"sdp": "x" * 12001}),
        ("ice_candidate", {"candidate": "x" * 4001}),
        ("offer", {"sdp": "valid", "extra": "x" * 16000}),
    ],
)
def test_invalid_signal_payloads_are_rejected(
    service,
    repository,
    signal_type,
    payload,
):
    with pytest.raises(InvalidCallInputError):
        service.send_signal(
            call_id=CALL_ID,
            sender_id=CALLER,
            signal_type=signal_type,
            payload=payload,
        )

    assert repository.sent is None


def test_signal_payload_rejects_non_json_values(service, repository):
    with pytest.raises(InvalidCallInputError):
        service.send_signal(
            call_id=CALL_ID,
            sender_id=CALLER,
            signal_type="offer",
            payload={"sdp": float("nan")},
        )

    assert repository.sent is None


def test_signals_are_requested_for_authenticated_recipient(
    service,
    repository,
):
    result = service.list_signals(
        call_id=CALL_ID,
        recipient_id=CALLEE,
        after_signal_id=7,
    )

    assert result == []
    assert repository.signals == [{
        "call_id": CALL_ID,
        "recipient_id": CALLEE,
        "after_signal_id": 7,
    }]


def test_signal_cursor_must_be_nonnegative_integer(service, repository):
    with pytest.raises(InvalidCallInputError):
        service.list_signals(
            call_id=CALL_ID,
            recipient_id=CALLEE,
            after_signal_id=-1,
        )

    assert repository.signals == []



class FakeProfileRepository:
    def __init__(self):
        self.profiles = {
            CALLER: {"preferred_lang": "Hausa"},
            CALLEE: {"preferred_lang": "English"},
        }
        self.lookups = []

    def get_user_profile(self, user_id):
        self.lookups.append(user_id)
        return self.profiles.get(user_id)


class FakeTranslationService:
    SUPPORTED = {"Hausa", "English", "Arabic"}

    def __init__(self):
        self.calls = []

    def validate_language(self, language):
        if language not in self.SUPPORTED:
            raise ValueError("Unsupported language")

    def transcribe_and_translate(
        self, audio_bytes, mime_type, source_language, target_language
    ):
        self.calls.append((
            audio_bytes, mime_type, source_language, target_language
        ))
        return "Sannu", "Hello"


def make_interpretation_service(repository):
    profiles = FakeProfileRepository()
    translator = FakeTranslationService()
    service = CallsService(
        repository,
        profile_repository=profiles,
        translation_service=translator,
    )
    return service, profiles, translator


def test_interpret_audio_uses_speaker_and_listener_profile_languages(
    repository,
):
    repository.call["status"] = "accepted"
    service, profiles, translator = make_interpretation_service(repository)

    result = service.interpret_audio_segment(
        call_id=CALL_ID,
        speaker_id=CALLER,
        audio_bytes=b"short-audio",
        mime_type="audio/webm",
    )

    assert result == {
        "transcription": "Sannu",
        "translation": "Hello",
        "source_language": "Hausa",
        "target_language": "English",
    }
    assert profiles.lookups == [CALLER, CALLEE]
    assert translator.calls == [
        (b"short-audio", "audio/webm", "Hausa", "English")
    ]


def test_interpret_audio_reverses_language_direction_for_other_speaker(
    repository,
):
    repository.call["status"] = "accepted"
    service, _, translator = make_interpretation_service(repository)

    result = service.interpret_audio_segment(
        call_id=CALL_ID,
        speaker_id=CALLEE,
        audio_bytes=b"short-audio",
        mime_type="audio/webm",
    )

    assert result["source_language"] == "English"
    assert result["target_language"] == "Hausa"
    assert translator.calls[0][2:] == ("English", "Hausa")


def test_interpret_audio_requires_accepted_call(repository):
    service, _, translator = make_interpretation_service(repository)

    with pytest.raises(CallStateConflictError):
        service.interpret_audio_segment(
            call_id=CALL_ID,
            speaker_id=CALLER,
            audio_bytes=b"short-audio",
            mime_type="audio/webm",
        )

    assert translator.calls == []


def test_interpret_audio_rejects_nonparticipant(repository):
    repository.call["status"] = "accepted"
    service, _, translator = make_interpretation_service(repository)

    with pytest.raises(CallForbiddenError):
        service.interpret_audio_segment(
            call_id=CALL_ID,
            speaker_id=OUTSIDER,
            audio_bytes=b"short-audio",
            mime_type="audio/webm",
        )

    assert translator.calls == []


def test_interpret_audio_rejects_unsupported_profile_language(repository):
    repository.call["status"] = "accepted"
    profiles = FakeProfileRepository()
    profiles.profiles[CALLEE]["preferred_lang"] = "Klingon"
    translator = FakeTranslationService()
    service = CallsService(
        repository,
        profile_repository=profiles,
        translation_service=translator,
    )

    with pytest.raises(InvalidCallInputError):
        service.interpret_audio_segment(
            call_id=CALL_ID,
            speaker_id=CALLER,
            audio_bytes=b"short-audio",
            mime_type="audio/webm",
        )

    assert translator.calls == []


@pytest.mark.parametrize("audio_bytes", [b"", b"x" * (1024 * 1024 + 1)])
def test_interpret_audio_rejects_empty_or_oversized_segment(
    repository, audio_bytes
):
    repository.call["status"] = "accepted"
    service, _, translator = make_interpretation_service(repository)

    with pytest.raises(InvalidCallInputError):
        service.interpret_audio_segment(
            call_id=CALL_ID,
            speaker_id=CALLER,
            audio_bytes=audio_bytes,
            mime_type="audio/webm",
        )

    assert translator.calls == []
