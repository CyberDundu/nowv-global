"""Google Translate-backed speech generation for translated messages."""

from __future__ import annotations

import io

from gtts import gTTS

from app.services.gemini_service import LANGUAGES


class GTTSpeechService:
    """Generate MP3 speech independently of the Gemini translation service."""

    def synthesize(self, text: str, language: str) -> bytes:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Speech text is empty.")

        language_config = LANGUAGES.get(language)
        if not isinstance(language_config, dict):
            raise ValueError("Unsupported speech language.")

        language_code = language_config.get("tts")
        if not isinstance(language_code, str) or not language_code:
            raise ValueError("Unsupported speech language.")

        buffer = io.BytesIO()
        try:
            gTTS(text=text.strip()[:4500], lang=language_code).write_to_fp(buffer)
        except Exception as exc:
            raise RuntimeError("Speech generation is temporarily unavailable.") from exc

        audio = buffer.getvalue()
        if not audio:
            raise RuntimeError("Speech generation returned empty audio.")

        return audio
