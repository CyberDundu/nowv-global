from __future__ import annotations

import os
import re
import tempfile
import warnings
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID

from PIL import Image, ImageOps, UnidentifiedImageError


PRODUCT_IMAGE_BUCKET = "nowv-product-images"
MAX_PRODUCT_IMAGE_BYTES = 5 * 1024 * 1024
MAX_PRODUCT_IMAGE_PIXELS = 24_000_000
MAX_PRODUCT_IMAGE_DIMENSION = 2400

INPUT_IMAGE_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
}


class ProductImageStorageError(RuntimeError):
    """Product-image validation or private storage operation failed."""


def _safe_storage_path(storage_path: str) -> Path:
    if not isinstance(storage_path, str):
        raise ProductImageStorageError("Invalid product-image path.")

    parts = storage_path.split("/")
    if len(parts) != 2 or not parts[1].endswith(".webp"):
        raise ProductImageStorageError("Invalid product-image path.")

    try:
        product_id = UUID(parts[0])
        image_id = UUID(parts[1][:-5])
    except (TypeError, ValueError, AttributeError):
        raise ProductImageStorageError("Invalid product-image path.") from None

    if str(product_id) != parts[0] or str(image_id) + ".webp" != parts[1]:
        raise ProductImageStorageError("Invalid product-image path.")

    return Path(parts[0]) / parts[1]


def normalize_product_image(
    filename: str,
    content: bytes,
) -> tuple[bytes, dict[str, Any]]:
    """Decode and normalize an uploaded image into metadata-free WebP."""

    if not isinstance(filename, str) or not filename.strip():
        raise ProductImageStorageError("An image filename is required.")

    clean_filename = filename.strip().replace("\\", "/").split("/")[-1]
    extension = Path(clean_filename).suffix.lower()
    expected_format = INPUT_IMAGE_FORMATS.get(extension)

    if expected_format is None:
        raise ProductImageStorageError(
            "Only JPEG, PNG and WebP product images are supported."
        )

    if not isinstance(content, bytes) or not content:
        raise ProductImageStorageError("The product image is empty.")

    if len(content) > MAX_PRODUCT_IMAGE_BYTES:
        raise ProductImageStorageError(
            "Product images must not exceed 5 MiB."
        )

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)

            with Image.open(BytesIO(content)) as source:
                actual_format = source.format
                if actual_format != expected_format:
                    raise ProductImageStorageError(
                        "Image contents do not match the selected file format."
                    )

                if getattr(source, "n_frames", 1) != 1:
                    raise ProductImageStorageError(
                        "Animated product images are not supported."
                    )

                width, height = source.size
                if (
                    width < 1
                    or height < 1
                    or width * height > MAX_PRODUCT_IMAGE_PIXELS
                ):
                    raise ProductImageStorageError(
                        "Product image dimensions are too large."
                    )

                source.verify()

            with Image.open(BytesIO(content)) as source:
                source.load()
                has_alpha = (
                    "A" in source.getbands()
                    or "transparency" in source.info
                )

                image = ImageOps.exif_transpose(source)
                image.thumbnail(
                    (MAX_PRODUCT_IMAGE_DIMENSION, MAX_PRODUCT_IMAGE_DIMENSION),
                    Image.Resampling.LANCZOS,
                )
                image = image.convert("RGBA" if has_alpha else "RGB")

                output = BytesIO()
                image.save(
                    output,
                    format="WEBP",
                    quality=82,
                    method=6,
                )
                normalized = output.getvalue()

        if not normalized or len(normalized) > MAX_PRODUCT_IMAGE_BYTES:
            raise ProductImageStorageError(
                "The processed product image exceeds the 5 MiB limit."
            )

        return normalized, {
            "mime_type": "image/webp",
            "size_bytes": len(normalized),
            "width": image.width,
            "height": image.height,
            "filename": clean_filename[:180],
        }

    except ProductImageStorageError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        ValueError,
    ) as exc:
        raise ProductImageStorageError(
            "The uploaded file is not a valid supported image."
        ) from exc


class PrivateProductImageStorage:
    """Private filesystem storage for local development and tests."""

    def __init__(self, root: str | Path | None = None) -> None:
        configured = root or os.environ.get("NOWV_PRODUCT_IMAGE_DIR")
        base = configured or (
            Path.home() / ".nowv-private-media" / "product-images"
        )
        self.root = Path(os.path.abspath(Path(base).expanduser()))

    @staticmethod
    def _safe_path(storage_path: str) -> Path:
        return _safe_storage_path(storage_path)

    def _ensure_root(self) -> None:
        if self.root.is_symlink():
            raise ProductImageStorageError(
                "Invalid private product-image directory."
            )

        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

        if self.root.is_symlink() or not self.root.is_dir():
            raise ProductImageStorageError(
                "Invalid private product-image directory."
            )

        os.chmod(self.root, 0o700)

    def save(self, storage_path: str, content: bytes) -> None:
        relative = self._safe_path(storage_path)

        if not isinstance(content, bytes) or not (
            1 <= len(content) <= MAX_PRODUCT_IMAGE_BYTES
        ):
            raise ProductImageStorageError("Invalid product-image content.")

        destination = self.root / relative
        try:
            self._ensure_root()

            directory = destination.parent
            if directory.is_symlink():
                raise ProductImageStorageError(
                    "Invalid product-image directory."
                )

            directory.mkdir(mode=0o700, exist_ok=True)
            if directory.is_symlink() or not directory.is_dir():
                raise ProductImageStorageError(
                    "Invalid product-image directory."
                )

            os.chmod(directory, 0o700)

            fd, temporary_name = tempfile.mkstemp(
                prefix=".product-image-",
                dir=directory,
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

        except ProductImageStorageError:
            raise
        except OSError as exc:
            raise ProductImageStorageError(
                "Private product-image storage is unavailable."
            ) from exc

    def _target(self, storage_path: str) -> tuple[Path, Path]:
        relative = self._safe_path(storage_path)
        directory = self.root / relative.parts[0]
        target = directory / relative.parts[1]

        try:
            if self.root.is_symlink() or directory.is_symlink():
                raise ProductImageStorageError(
                    "Invalid product-image storage path."
                )
            if target.is_symlink():
                raise ProductImageStorageError(
                    "Invalid product-image storage path."
                )

            resolved_root = self.root.resolve(strict=True)
            resolved_directory = directory.resolve(strict=True)
            resolved_target = target.resolve(strict=True)

            if (
                not resolved_directory.is_relative_to(resolved_root)
                or not resolved_target.is_relative_to(resolved_directory)
                or resolved_target.parent != resolved_directory
            ):
                raise ProductImageStorageError(
                    "Invalid product-image storage path."
                )

        except OSError as exc:
            raise ProductImageStorageError(
                "Product image is unavailable."
            ) from exc

        return resolved_directory, resolved_target

    def read(self, storage_path: str) -> bytes:
        _, target = self._target(storage_path)

        try:
            if not target.is_file():
                raise ProductImageStorageError("Product image not found.")

            size = target.stat().st_size
            if not 1 <= size <= MAX_PRODUCT_IMAGE_BYTES:
                raise ProductImageStorageError(
                    "Stored product image has an invalid size."
                )

            content = target.read_bytes()
            if len(content) != size:
                raise ProductImageStorageError(
                    "Stored product image failed integrity validation."
                )

            return content

        except OSError as exc:
            raise ProductImageStorageError(
                "Product image is unavailable."
            ) from exc

    def delete(self, storage_path: str) -> None:
        parent, target = self._target(storage_path)

        try:
            target.unlink(missing_ok=True)
            if parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError as exc:
            raise ProductImageStorageError(
                "Product-image cleanup failed."
            ) from exc


class SupabaseProductImageStorage:
    """Private Supabase Storage adapter using a server-side client."""

    def __init__(self, storage_client: Any) -> None:
        self.storage_client = storage_client

    @staticmethod
    def _safe_path(storage_path: str) -> str:
        return _safe_storage_path(storage_path).as_posix()

    def save(self, storage_path: str, content: bytes) -> None:
        path = self._safe_path(storage_path)
        if not isinstance(content, bytes) or not (
            1 <= len(content) <= MAX_PRODUCT_IMAGE_BYTES
        ):
            raise ProductImageStorageError("Invalid product-image content.")

        try:
            bucket = self.storage_client.from_(PRODUCT_IMAGE_BUCKET)
            bucket.upload(
                path,
                content,
                {
                    "content-type": "image/webp",
                    "cache-control": "3600",
                    "upsert": "false",
                },
            )
        except Exception as exc:
            raise ProductImageStorageError(
                "Product-image upload is unavailable."
            ) from exc

    def read(self, storage_path: str) -> bytes:
        path = self._safe_path(storage_path)

        try:
            bucket = self.storage_client.from_(PRODUCT_IMAGE_BUCKET)
            content = bucket.download(path)
        except Exception as exc:
            raise ProductImageStorageError(
                "Product image is unavailable."
            ) from exc

        if (
            not isinstance(content, bytes)
            or not 1 <= len(content) <= MAX_PRODUCT_IMAGE_BYTES
        ):
            raise ProductImageStorageError(
                "Stored product image has an invalid size."
            )

        return content

    def delete(self, storage_path: str) -> None:
        path = self._safe_path(storage_path)

        try:
            bucket = self.storage_client.from_(PRODUCT_IMAGE_BUCKET)
            bucket.remove([path])
        except Exception as exc:
            raise ProductImageStorageError(
                "Product-image cleanup failed."
            ) from exc
