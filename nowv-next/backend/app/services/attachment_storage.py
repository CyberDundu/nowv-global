from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4


MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
MAX_FILENAME_LENGTH = 180

ATTACHMENT_TYPES = {
    ".jpg": ("image/jpeg", "photo"),
    ".jpeg": ("image/jpeg", "photo"),
    ".png": ("image/png", "photo"),
    ".webp": ("image/webp", "photo"),
    ".gif": ("image/gif", "photo"),
    ".mp4": ("video/mp4", "video"),
    ".mov": ("video/quicktime", "video"),
    ".webm": ("video/webm", "video"),
    ".pdf": ("application/pdf", "document"),
    ".txt": ("text/plain", "document"),
    ".csv": ("text/csv", "document"),
    ".doc": ("application/msword", "document"),
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "document",
    ),
    ".xls": ("application/vnd.ms-excel", "document"),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "document",
    ),
    ".ppt": ("application/vnd.ms-powerpoint", "document"),
    ".pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "document",
    ),
}

ZIP_OFFICE_EXTENSIONS = {".docx", ".xlsx", ".pptx"}
OLE_OFFICE_EXTENSIONS = {".doc", ".xls", ".ppt"}
OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_SIGNATURE = b"PK\x03\x04"


class AttachmentStorageError(RuntimeError):
    """Private attachment storage or validation failed."""

class AttachmentStorage(Protocol):
    def save(
        self,
        *,
        conversation_id: str,
        filename: str,
        content: bytes,
    ) -> tuple[str, dict]: ...

    def read(self, storage_path: str) -> bytes: ...

    def delete(self, storage_path: str) -> None: ...


def _safe_filename(filename: str) -> str:
    if not isinstance(filename, str) or not filename.strip():
        raise AttachmentStorageError("A filename is required.")

    # Strip both POSIX and Windows directory components.
    name = filename.strip().replace("\\", "/").split("/")[-1]
    if name in {"", ".", ".."}:
        raise AttachmentStorageError("Invalid attachment filename.")

    suffix = Path(name).suffix.lower()
    if suffix not in ATTACHMENT_TYPES:
        raise AttachmentStorageError("Unsupported attachment format.")

    stem = Path(name).stem
    stem = re.sub(r"[^\w .()-]", "_", stem, flags=re.UNICODE).strip(" .")
    if not stem:
        stem = "attachment"

    safe = f"{stem[:MAX_FILENAME_LENGTH - len(suffix)]}{suffix}"
    return safe


def validate_attachment(filename: str, content: bytes) -> dict:
    safe_name = _safe_filename(filename)

    if not isinstance(content, bytes) or not content:
        raise AttachmentStorageError("The attachment is empty.")

    if len(content) > MAX_ATTACHMENT_BYTES:
        raise AttachmentStorageError("Attachment exceeds the 50 MB limit.")

    suffix = Path(safe_name).suffix.lower()
    mime_type, kind = ATTACHMENT_TYPES[suffix]

    valid = False

    if suffix in {".jpg", ".jpeg"}:
        valid = content.startswith(b"\xff\xd8\xff")
    elif suffix == ".png":
        valid = content.startswith(b"\x89PNG\r\n\x1a\n")
    elif suffix == ".webp":
        valid = (
            len(content) >= 12
            and content.startswith(b"RIFF")
            and content[8:12] == b"WEBP"
        )
    elif suffix == ".gif":
        valid = content.startswith((b"GIF87a", b"GIF89a"))
    elif suffix in {".mp4", ".mov"}:
        valid = len(content) >= 12 and content[4:8] == b"ftyp"
        if suffix == ".mov" and valid:
            valid = content[8:12] == b"qt  "
    elif suffix == ".webm":
        valid = content.startswith(b"\x1a\x45\xdf\xa3")
    elif suffix == ".pdf":
        valid = content.startswith(b"%PDF-")
    elif suffix in {".txt", ".csv"}:
        try:
            content.decode("utf-8")
            valid = b"\x00" not in content
        except UnicodeDecodeError:
            valid = False
    elif suffix in ZIP_OFFICE_EXTENSIONS:
        valid = content.startswith(ZIP_SIGNATURE)
    elif suffix in OLE_OFFICE_EXTENSIONS:
        valid = content.startswith(OLE_SIGNATURE)

    if not valid:
        raise AttachmentStorageError(
            "Attachment contents do not match the selected file format."
        )

    return {
        "filename": safe_name,
        "mime_type": mime_type,
        "kind": kind,
        "size_bytes": len(content),
    }


class PrivateAttachmentStorage:
    """Private local attachment storage, separate from voice recordings."""

    def __init__(self, root: str | Path | None = None) -> None:
        configured = root or os.environ.get("NOWV_PRIVATE_MEDIA_DIR")
        base = Path(
            configured or (Path.home() / ".nowv-private-media")
        ).expanduser().resolve()
        self.root = base / "attachments"

    @staticmethod
    def _safe_path(storage_path: str) -> Path:
        if not isinstance(storage_path, str):
            raise AttachmentStorageError("Invalid attachment storage path.")

        parts = storage_path.split("/")
        uuid_pattern = (
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
        )

        if (
            len(parts) != 2
            or not re.fullmatch(uuid_pattern, parts[0])
            or not re.fullmatch(
                uuid_pattern + r"\.(jpg|jpeg|png|webp|gif|mp4|mov|webm|"
                r"pdf|txt|csv|doc|docx|xls|xlsx|ppt|pptx)",
                parts[1],
                flags=re.IGNORECASE,
            )
        ):
            raise AttachmentStorageError("Invalid attachment storage path.")

        return Path(parts[0]) / parts[1]

    def save(
        self,
        *,
        conversation_id: str,
        filename: str,
        content: bytes,
    ) -> tuple[str, dict]:
        try:
            conversation = str(UUID(conversation_id))
        except (TypeError, ValueError):
            raise AttachmentStorageError("Invalid conversation.") from None

        info = validate_attachment(filename, content)
        extension = Path(info["filename"]).suffix.lower()
        relative = f"{conversation}/{uuid4()}{extension}"
        destination = self.root / self._safe_path(relative)

        try:
            # Never follow a symlink at either storage directory level.
            if self.root.is_symlink():
                raise AttachmentStorageError(
                    "Invalid private attachment storage directory."
                )

            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

            if self.root.is_symlink() or not self.root.is_dir():
                raise AttachmentStorageError(
                    "Invalid private attachment storage directory."
                )

            conversation_directory = destination.parent

            if conversation_directory.is_symlink():
                raise AttachmentStorageError(
                    "Invalid attachment conversation directory."
                )

            try:
                conversation_directory.mkdir(mode=0o700)
            except FileExistsError:
                pass

            if (
                conversation_directory.is_symlink()
                or not conversation_directory.is_dir()
            ):
                raise AttachmentStorageError(
                    "Invalid attachment conversation directory."
                )

            os.chmod(conversation_directory, 0o700)

            fd, temporary_name = tempfile.mkstemp(
                prefix=".attachment-",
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
            raise AttachmentStorageError(
                "Private attachment storage is unavailable."
            ) from exc

        return relative, info

    def _target(self, storage_path: str) -> tuple[Path, Path]:
        relative = self._safe_path(storage_path)
        directory = self.root / relative.parts[0]
        target = directory / relative.parts[1]

        try:
            if directory.is_symlink() or target.is_symlink():
                raise AttachmentStorageError("Invalid attachment storage path.")

            resolved_directory = directory.resolve(strict=True)
            resolved_target = target.resolve(strict=True)

            if (
                not resolved_directory.is_relative_to(self.root)
                or not resolved_target.is_relative_to(resolved_directory)
                or resolved_target.parent != resolved_directory
            ):
                raise AttachmentStorageError("Invalid attachment storage path.")

        except OSError as exc:
            raise AttachmentStorageError(
                "Attachment is unavailable."
            ) from exc

        return resolved_directory, resolved_target

    def read(self, storage_path: str) -> bytes:
        _, target = self._target(storage_path)

        try:
            if not target.is_file():
                raise AttachmentStorageError("Attachment not found.")

            if target.stat().st_size > MAX_ATTACHMENT_BYTES:
                raise AttachmentStorageError("Stored attachment is invalid.")

            content = target.read_bytes()
            if not content:
                raise AttachmentStorageError("Stored attachment is empty.")

            return content

        except OSError as exc:
            raise AttachmentStorageError(
                "Attachment is unavailable."
            ) from exc

    def delete(self, storage_path: str) -> None:
        parent, target = self._target(storage_path)

        try:
            target.unlink(missing_ok=True)
            if parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError as exc:
            raise AttachmentStorageError(
                "Attachment cleanup failed."
            ) from exc


class SupabaseAttachmentStorage:
    """Private chat attachment storage backed by Supabase Storage."""

    BUCKET = "nowv-message-attachments"

    def __init__(self, storage_client) -> None:
        self.storage_client = storage_client

    @staticmethod
    def _safe_path(storage_path: str) -> str:
        return PrivateAttachmentStorage._safe_path(storage_path).as_posix()

    def save(
        self,
        *,
        conversation_id: str,
        filename: str,
        content: bytes,
    ) -> tuple[str, dict]:
        try:
            conversation = str(UUID(conversation_id))
        except (TypeError, ValueError):
            raise AttachmentStorageError("Invalid conversation.") from None

        info = validate_attachment(filename, content)
        extension = Path(info["filename"]).suffix.lower()
        relative = f"{conversation}/{uuid4()}{extension}"
        path = self._safe_path(relative)

        try:
            bucket = self.storage_client.from_(self.BUCKET)
            bucket.upload(
                path,
                content,
                {
                    "content-type": info["mime_type"],
                    "cache-control": "0",
                    "upsert": "false",
                },
            )
        except Exception as exc:
            raise AttachmentStorageError(
                "Private attachment storage is unavailable."
            ) from exc

        return path, info

    def read(self, storage_path: str) -> bytes:
        path = self._safe_path(storage_path)

        try:
            bucket = self.storage_client.from_(self.BUCKET)
            content = bucket.download(path)
        except Exception as exc:
            raise AttachmentStorageError(
                "Attachment is unavailable."
            ) from exc

        if (
            not isinstance(content, bytes)
            or not 1 <= len(content) <= MAX_ATTACHMENT_BYTES
        ):
            raise AttachmentStorageError(
                "Stored attachment has an invalid size."
            )

        return content

    def delete(self, storage_path: str) -> None:
        path = self._safe_path(storage_path)

        try:
            bucket = self.storage_client.from_(self.BUCKET)
            bucket.remove([path])
        except Exception as exc:
            raise AttachmentStorageError(
                "Attachment cleanup failed."
            ) from exc
