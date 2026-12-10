import base64

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.services.gemini_service import (
    GeminiServiceError,
    GeminiTimeoutError,
    GeminiTranslationService,
    LANGUAGES,
)


def response(status=200, payload=None):
    class FakeResponse:
        status_code = status

        def json(self):
            return payload

    return FakeResponse()


def candidate(text):
    return {
        "candidates": [{
            "content": {
                "parts": [{"text": text}],
            },
        }],
    }


def make_service(responses, *, primary=None, fallback=None, api_key=True):
    calls = {"requests": [], "client_options": []}
    remaining = list(responses)

    class FakeClient:
        def __init__(self, **options):
            calls["client_options"].append(options)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, *, headers, json):
            calls["requests"].append({
                "url": url,
                "headers": headers,
                "json": json,
            })
            item = remaining.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item

    class FakeClientFactory:
        def __call__(self, **options):
            return FakeClient(**options)

    settings = Settings(
        _env_file=None,
        gemini_api_key=(
            SecretStr("test-only-key") if api_key else None
        ),
        gemini_translation_model=primary or "gemini-3.8-flash",
        gemini_fallback_model=fallback or "gemini-3.5-flash-lite",
    )
    service = GeminiTranslationService(
        settings,
        timeout_seconds=12.0,
        client_factory=FakeClientFactory(),
    )
    return service, calls


def test_text_translation_builds_correct_gemini_request():
    service, calls = make_service([
        response(payload=candidate("Bonjour")),
    ])

    result = service.translate_text(
        "Good morning",
        "English",
        "French",
    )

    assert result == "Bonjour"
    request = calls["requests"][0]
    assert request["url"].endswith(
        "/gemini-3.8-flash:generateContent"
    )
    assert request["headers"]["x-goog-api-key"] == "test-only-key"
    assert request["headers"]["Content-Type"] == "application/json"
    assert request["json"]["generationConfig"]["temperature"] == 0.2
    assert "English" in request["json"]["contents"][0]["parts"][0]["text"]
    prompt = request["json"]["contents"][0]["parts"][0]["text"]
    assert "internationally recognized English forms" in prompt
    assert "China must remain China, never Sin" in prompt
    assert "French" in request["json"]["contents"][0]["parts"][0]["text"]
    assert "Good morning" in request["json"]["contents"][0]["parts"][0]["text"]
    assert calls["client_options"] == [{
        "timeout": 12.0,
        "follow_redirects": False,
    }]


def test_text_translation_uses_fallback_after_primary_model_404():
    service, calls = make_service([
        response(status=404, payload={}),
        response(payload=candidate("Hola")),
    ])

    assert service.translate_text("Hello", "English", "Spanish") == "Hola"
    assert calls["requests"][0]["url"].endswith(
        "/gemini-3.8-flash:generateContent"
    )
    assert calls["requests"][1]["url"].endswith(
        "/gemini-3.5-flash-lite:generateContent"
    )


def test_text_translation_uses_fallback_after_invalid_response_shape():
    service, calls = make_service([
        response(payload=[]),
        response(payload=candidate("Salut")),
    ])

    assert service.translate_text("Hello", "English", "French") == "Salut"
    assert len(calls["requests"]) == 2


@pytest.mark.parametrize("status", [400, 401, 403])
def test_client_and_authentication_errors_do_not_try_fallback(status):
    service, calls = make_service([
        response(status=status, payload={}),
        response(payload=candidate("should not be used")),
    ])

    with pytest.raises(GeminiServiceError):
        service.translate_text("Hello", "English", "French")

    assert len(calls["requests"]) == 1


def test_same_language_translation_does_not_call_gemini():
    service, calls = make_service([])

    assert service.translate_text(
        "  Keep this original  ",
        "English",
        "English",
    ) == "Keep this original"
    assert calls["requests"] == []


def test_missing_api_key_fails_without_request():
    service, calls = make_service([], api_key=False)

    with pytest.raises(GeminiServiceError, match="not configured"):
        service.translate_text("Hello", "English", "French")

    assert calls["requests"] == []


def test_audio_request_encodes_private_audio_and_requests_json():
    service, calls = make_service([
        response(payload=candidate(
            '{"transcription":"Hello","translation":"你好"}'
        )),
    ])
    audio = b"private-audio-bytes"

    transcription, translation = service.transcribe_and_translate(
        audio,
        "audio/webm",
        "English",
        "Mandarin Chinese",
    )

    assert (transcription, translation) == ("Hello", "你好")
    request = calls["requests"][0]
    parts = request["json"]["contents"][0]["parts"]
    assert parts[0]["inlineData"]["mimeType"] == "audio/webm"
    assert parts[0]["inlineData"]["data"] == (
        base64.b64encode(audio).decode("ascii")
    )
    assert request["json"]["generationConfig"]["responseMimeType"] == (
        "application/json"
    )
    assert "English" in parts[1]["text"]
    assert "Mandarin Chinese" in parts[1]["text"]
    assert "internationally recognized English forms" in parts[1]["text"]
    assert "China must remain China, never Sin" in parts[1]["text"]


def test_audio_retries_once_after_both_models_return_503(monkeypatch):
    service, calls = make_service([
        response(status=503, payload={}),
        response(status=503, payload={}),
        response(payload=candidate(
            '{"transcription":"Hello","translation":"Bonjour"}'
        )),
    ])
    sleep_calls = []
    monkeypatch.setattr(
        "app.services.gemini_service.time.sleep",
        sleep_calls.append,
    )

    result = service.transcribe_and_translate(
        b"audio", "audio/webm", "English", "French"
    )

    assert result == ("Hello", "Bonjour")
    assert len(calls["requests"]) == 3
    assert sleep_calls == [1.0]


def test_audio_503_retry_is_limited_to_one_retry(monkeypatch):
    service, calls = make_service([
        response(status=503, payload={}),
        response(status=503, payload={}),
        response(status=503, payload={}),
        response(status=503, payload={}),
    ])
    sleep_calls = []
    monkeypatch.setattr(
        "app.services.gemini_service.time.sleep",
        sleep_calls.append,
    )

    with pytest.raises(GeminiServiceError, match="HTTP 503"):
        service.transcribe_and_translate(
            b"audio", "audio/webm", "English", "French"
        )

    assert len(calls["requests"]) == 4
    assert sleep_calls == [1.0]


def test_audio_retries_once_after_fallback_times_out(monkeypatch):
    service, calls = make_service([
        response(status=503, payload={}),
        httpx.ReadTimeout("provider timed out"),
        response(payload=candidate(
            '{"transcription":"Hello","translation":"Bonjour"}'
        )),
    ])
    sleep_calls = []
    monkeypatch.setattr(
        "app.services.gemini_service.time.sleep",
        sleep_calls.append,
    )

    result = service.transcribe_and_translate(
        b"audio", "audio/webm", "English", "French"
    )

    assert result == ("Hello", "Bonjour")
    assert len(calls["requests"]) == 3
    assert sleep_calls == [1.0]


def test_audio_timeout_retry_is_limited_to_one_retry(monkeypatch):
    service, calls = make_service([
        response(status=503, payload={}),
        httpx.ReadTimeout("first provider timeout"),
        response(status=503, payload={}),
        httpx.ReadTimeout("second provider timeout"),
    ])
    sleep_calls = []
    monkeypatch.setattr(
        "app.services.gemini_service.time.sleep",
        sleep_calls.append,
    )

    with pytest.raises(GeminiTimeoutError, match="ReadTimeout"):
        service.transcribe_and_translate(
            b"audio", "audio/webm", "English", "French"
        )

    assert len(calls["requests"]) == 4
    assert sleep_calls == [1.0]


def test_text_translation_does_not_retry_timeouts():
    service, calls = make_service([
        httpx.ReadTimeout("primary timeout"),
        httpx.ReadTimeout("fallback timeout"),
    ])

    with pytest.raises(GeminiTimeoutError):
        service.translate_text("Hello", "English", "French")

    assert len(calls["requests"]) == 2


def test_video_translation_does_not_retry_timeouts():
    service, calls = make_service([
        httpx.ReadTimeout("primary timeout"),
        httpx.ReadTimeout("fallback timeout"),
    ])

    with pytest.raises(GeminiTimeoutError):
        service.transcribe_and_translate_video(
            b"video", "video/mp4", "English", "French"
        )

    assert len(calls["requests"]) == 2


def test_audio_rejects_invalid_provider_json():
    service, _ = make_service([
        response(payload=candidate("not-json")),
        response(payload=candidate("not-json")),
    ])

    with pytest.raises(GeminiServiceError, match="invalid speech translation"):
        service.transcribe_and_translate(
            b"audio",
            "audio/webm",
            "English",
            "French",
        )


@pytest.mark.parametrize(
    "audio,mime_type,source,target",
    [
        (b"", "audio/webm", "English", "French"),
        (b"audio", "text/plain", "English", "French"),
        (b"audio", "audio/webm", "Unknown", "French"),
        (b"audio", "audio/webm", "English", "Unknown"),
    ],
)
def test_audio_validation_rejects_invalid_input(
    audio, mime_type, source, target
):
    service, calls = make_service([])

    with pytest.raises(ValueError):
        service.transcribe_and_translate(
            audio, mime_type, source, target
        )

    assert calls["requests"] == []


def test_unsupported_text_language_is_rejected():
    service, calls = make_service([])

    with pytest.raises(ValueError):
        service.translate_text("Hello", "Unknown", "French")

    assert calls["requests"] == []


def test_default_gemini_models_are_supported_model_ids():
    settings = Settings(_env_file=None)

    assert settings.gemini_translation_model == "gemini-3.8-flash"
    assert settings.gemini_fallback_model == "gemini-3.5-flash-lite"
    assert settings.gemini_translation_model
    assert settings.gemini_fallback_model
    assert LANGUAGES["Hausa"]


def test_speech_generation_uses_existing_gemini_api_key():
    import base64

    wav = b"RIFF" + (len(b"WAVEdata") + 4).to_bytes(4, "little") + b"WAVEdata"
    encoded = base64.b64encode(wav).decode("ascii")
    service, calls = make_service([response(payload={
        "steps": [{
            "type": "model_output",
            "content": [{"type": "audio", "data": encoded}],
        }],
    })])

    result = service.synthesize_speech("Bonjour", "French")

    assert result == wav
    request = calls["requests"][0]
    assert request["url"] == (
        "https://generativelanguage.googleapis.com/v1beta/interactions"
    )
    assert request["headers"]["x-goog-api-key"] == "test-only-key"
    assert request["json"]["model"] == "gemini-3.8-flash-tts"
    assert request["json"]["response_format"] == {"type": "audio"}
    assert request["json"]["input"][0]["content"][0]["text"] == "Bonjour"


def test_speech_generation_uses_lite_fallback_after_model_not_found():
    import base64

    wav = b"RIFF" + (len(b"WAVEdata") + 4).to_bytes(4, "little") + b"WAVEdata"
    encoded = base64.b64encode(wav).decode("ascii")
    service, calls = make_service([
        response(status=404, payload={}),
        response(payload={
            "steps": [{
                "type": "model_output",
                "content": [{"type": "audio", "data": encoded}],
            }],
        }),
    ])

    assert service.synthesize_speech("Hola", "Spanish") == wav
    assert calls["requests"][0]["json"]["model"] == "gemini-3.8-flash-tts"
    assert calls["requests"][1]["json"]["model"] == "gemini-3.8-flash-lite-tts"


def test_speech_generation_rejects_invalid_audio_response():
    import base64

    service, calls = make_service([
        response(payload={
            "steps": [{
                "type": "model_output",
                "content": [{
                    "type": "audio",
                    "data": base64.b64encode(b"not-a-wav").decode("ascii"),
                }],
            }],
        }),
        response(payload={}),
    ])

    with pytest.raises(GeminiServiceError):
        service.synthesize_speech("Bonjour", "French")
    assert len(calls["requests"]) == 2


def test_speech_generation_validates_text_and_language_before_request():
    service, calls = make_service([])

    with pytest.raises(ValueError):
        service.synthesize_speech("", "French")
    with pytest.raises(ValueError):
        service.synthesize_speech("Hello", "Unknown")

    assert calls["requests"] == []


def test_speech_generation_requires_existing_gemini_api_key():
    service, calls = make_service([], api_key=False)

    with pytest.raises(GeminiServiceError, match="not configured"):
        service.synthesize_speech("Bonjour", "French")

    assert calls["requests"] == []


@pytest.mark.parametrize(
    "mime_type",
    ["video/mp4", "video/quicktime", "video/webm"],
)
def test_video_translation_sends_video_and_returns_transcript(mime_type):
    service, calls = make_service([
        response(payload=candidate(
            '{"transcription":"Please send 20 units",'
            '"translation":"Veuillez envoyer 20 unités"}'
        )),
    ])

    video = b"private-video-content"
    transcript, translation = service.transcribe_and_translate_video(
        video,
        mime_type,
        "English",
        "French",
    )

    assert transcript == "Please send 20 units"
    assert translation == "Veuillez envoyer 20 unités"

    parts = calls["requests"][0]["json"]["contents"][0]["parts"]
    assert parts[0]["inlineData"]["mimeType"] == mime_type
    assert parts[0]["inlineData"]["data"] == (
        base64.b64encode(video).decode("ascii")
    )
    assert "video" in parts[1]["text"].lower()
    assert "English" in parts[1]["text"]
    assert "French" in parts[1]["text"]
    assert "internationally recognized English forms" in parts[1]["text"]
    assert "China must remain China, never Sin" in parts[1]["text"]
    assert calls["requests"][0]["json"]["generationConfig"][
        "responseMimeType"
    ] == "application/json"


def test_video_translation_rejects_invalid_input():
    service, calls = make_service([])

    invalid_inputs = [
        (b"", "video/mp4", "English", "French"),
        (b"video", "audio/webm", "English", "French"),
        (b"video", "video/mp4", "Unknown", "French"),
        (b"video", "video/mp4", "English", "Unknown"),
    ]

    for video, mime_type, source, target in invalid_inputs:
        with pytest.raises(ValueError):
            service.transcribe_and_translate_video(
                video, mime_type, source, target
            )

    assert calls["requests"] == []


def test_video_translation_rejects_oversized_video(monkeypatch):
    import app.services.gemini_service as gemini_module

    monkeypatch.setattr(
        gemini_module,
        "MAX_VIDEO_TRANSLATION_BYTES",
        4,
    )
    service, calls = make_service([])

    with pytest.raises(ValueError, match="20 MB"):
        service.transcribe_and_translate_video(
            b"12345",
            "video/mp4",
            "English",
            "French",
        )

    assert calls["requests"] == []


def test_video_translation_rejects_invalid_provider_json():
    service, calls = make_service([
        response(payload=candidate("not-json")),
        response(payload=candidate("not-json")),
    ])

    with pytest.raises(GeminiServiceError, match="invalid video translation"):
        service.transcribe_and_translate_video(
            b"video",
            "video/mp4",
            "English",
            "French",
        )

    assert len(calls["requests"]) == 1
