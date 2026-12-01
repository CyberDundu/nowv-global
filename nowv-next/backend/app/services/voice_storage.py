from __future__ import annotations

import os
import re
import tempfile

from pathlib import Path
from typing import Any, Protocol
from uuid import UUID, uuid4


MAX_VOICE_BYTES = 10 * 1024 * 1024
SUPABASE_VOICE_BUCKET = "nowv-voice-notes"


class VoiceStorage(Protocol):
    def save(
        self, *, conversation_id: str, mime_type: str, content: bytes
    ) -> str: ...

    def read(self, storage_path: str) -> bytes: ...

    def delete(self, storage_path: str) -> None: ...

VOICE_MIME_EXTENSIONS = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/mp4": ".mp4",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
}


class VoiceStorageError(RuntimeError):
    """Private voice storage could not complete the operation."""


class PrivateVoiceStorage:
    """Private local voice storage; never mounted as public web content."""

    def __init__(self, root: str | Path | None = None) -> None:
        configured = root or os.environ.get("NOWV_PRIVATE_MEDIA_DIR")
        self.root = Path(
            configured or (Path.home() / ".nowv-private-media")
        ).expanduser().resolve()

    @staticmethod
    def _safe_path(storage_path: str) -> Path:
        if not isinstance(storage_path, str):
            raise VoiceStorageError("Invalid voice storage path.")

        parts = storage_path.split("/")
        if (
            len(parts) != 2
            or not re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                parts[0],
            )
            or not re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\."
                r"(webm|ogg|mp4|mp3|wav)",
                parts[1],
            )
        ):
            raise VoiceStorageError("Invalid voice storage path.")

        return Path(parts[0]) / parts[1]

    def save(
        self,
        *,
        conversation_id: str,
        mime_type: str,
        content: bytes,
    ) -> str:
        try:
            conversation = str(UUID(conversation_id))
        except (TypeError, ValueError):
            raise VoiceStorageError("Invalid conversation.") from None

        extension = VOICE_MIME_EXTENSIONS.get(mime_type)
        if extension is None:
            raise VoiceStorageError("Unsupported audio format.")

        if not isinstance(content, bytes) or not 1 <= len(content) <= MAX_VOICE_BYTES:
            raise VoiceStorageError("Voice recording size is invalid.")

        filename = f"{uuid4()}{extension}"
        relative = f"{conversation}/{filename}"
        destination = self.root / self._safe_path(relative)

        try:
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(destination.parent, 0o700)

            fd, temporary_name = tempfile.mkstemp(
                prefix=".voice-",
                dir=destination.parent,
            )
            try:
                with os.fdopen(fd, "wb") as output:
                    output.write(content)
                    output.flush()
                    os.fsync(output.fileno())
                os.chmod(temporary_name, 0o600)
                os.replace(temporary_name, destination)
            finally:
                if os.path.exists(temporary_name):
                    os.unlink(temporary_name)
        except OSError as exc:
            raise VoiceStorageError("Private voice storage is unavailable.") from exc

        return relative

    def _target(self, storage_path: str) -> tuple[Path, Path]:
        relative = self._safe_path(storage_path)
        directory = self.root / relative.parts[0]
        target = directory / relative.parts[1]

        try:
            if directory.is_symlink() or target.is_symlink():
                raise VoiceStorageError("Invalid voice storage path.")
            resolved_directory = directory.resolve(strict=True)
            resolved_target = target.resolve(strict=True)
            if (
                not resolved_directory.is_relative_to(self.root)
                or not resolved_target.is_relative_to(resolved_directory)
                or resolved_target.parent != resolved_directory
            ):
                raise VoiceStorageError("Invalid voice storage path.")
        except OSError as exc:
            raise VoiceStorageError("Voice recording is unavailable.") from exc

        return resolved_directory, resolved_target

    def read(self, storage_path: str) -> bytes:
        _, target = self._target(storage_path)
        try:
            if not target.is_file():
                raise VoiceStorageError("Voice recording not found.")
            if target.stat().st_size > MAX_VOICE_BYTES:
                raise VoiceStorageError("Stored voice recording is invalid.")
            return target.read_bytes()
        except OSError as exc:
            raise VoiceStorageError("Voice recording is unavailable.") from exc

    def delete(self, storage_path: str) -> None:
        parent, target = self._target(storage_path)
        try:
            target.unlink(missing_ok=True)
            if parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError as exc:
            raise VoiceStorageError("Voice cleanup failed.") from exc



class SupabaseVoiceStorage:
    """Private voice storage backed by Supabase Storage."""

    def __init__(self, storage_client: Any) -> None:
        self.storage_client = storage_client

    @staticmethod
    def _safe_path(storage_path: str) -> str:
        return PrivateVoiceStorage._safe_path(storage_path).as_posix()

    def save(
        self,
        *,
        conversation_id: str,
        mime_type: str,
        content: bytes,
    ) -> str:
        try:
            conversation = str(UUID(conversation_id))
        except (TypeError, ValueError):
            raise VoiceStorageError("Invalid conversation.") from None

        extension = VOICE_MIME_EXTENSIONS.get(mime_type)
        if extension is None:
            raise VoiceStorageError("Unsupported audio format.")

        if (
            not isinstance(content, bytes)
            or not 1 <= len(content) <= MAX_VOICE_BYTES
        ):
            raise VoiceStorageError("Voice recording size is invalid.")

        relative = f"{conversation}/{uuid4()}{extension}"
        path = self._safe_path(relative)

        try:
            bucket = self.storage_client.storage.from_(
                SUPABASE_VOICE_BUCKET
            )
            bucket.upload(
                path,
                content,
                {
                    "content-type": mime_type,
                    "cache-control": "0",
                    "upsert": "false",
                },
            )
        except Exception as exc:
            raise VoiceStorageError(
                "Private voice storage is unavailable."
            ) from exc

        return path

    def read(self, storage_path: str) -> bytes:
        path = self._safe_path(storage_path)

        try:
            bucket = self.storage_client.storage.from_(
                SUPABASE_VOICE_BUCKET
            )
            content = bucket.download(path)
        except Exception as exc:
            raise VoiceStorageError(
                "Voice recording is unavailable."
            ) from exc

        if (
            not isinstance(content, bytes)
            or not 1 <= len(content) <= MAX_VOICE_BYTES
        ):
            raise VoiceStorageError("Stored voice recording is invalid.")

        return content

    def delete(self, storage_path: str) -> None:
        path = self._safe_path(storage_path)

        try:
            bucket = self.storage_client.storage.from_(
                SUPABASE_VOICE_BUCKET
            )
            bucket.remove([path])
        except Exception as exc:
            raise VoiceStorageError("Voice cleanup failed.") from exc
