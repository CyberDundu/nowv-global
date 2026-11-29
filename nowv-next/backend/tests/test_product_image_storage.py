from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image

from app.services.product_image_storage import (
    MAX_PRODUCT_IMAGE_BYTES,
    PrivateProductImageStorage,
    ProductImageStorageError,
    SupabaseProductImageStorage,
    normalize_product_image,
)


def make_image(
    image_format="JPEG",
    size=(64, 48),
    color=(220, 100, 30),
):
    output = BytesIO()
    Image.new("RGB", size, color).save(output, format=image_format)
    return output.getvalue()


@pytest.mark.parametrize(
    ("filename", "image_format"),
    [
        ("photo.jpg", "JPEG"),
        ("photo.jpeg", "JPEG"),
        ("photo.png", "PNG"),
        ("photo.webp", "WEBP"),
    ],
)
def test_normalizes_supported_images_to_webp(filename, image_format):
    normalized, info = normalize_product_image(
        filename,
        make_image(image_format),
    )

    assert normalized.startswith(b"RIFF")
    assert normalized[8:12] == b"WEBP"
    assert info["mime_type"] == "image/webp"
    assert info["size_bytes"] == len(normalized)
    assert info["width"] == 64
    assert info["height"] == 48


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("photo.exe", b"not an image"),
        ("photo.jpg", b"%PDF-1.7"),
        ("photo.png", make_image("JPEG")),
        ("photo.webp", b"not an image"),
        ("photo.jpg", b""),
    ],
)
def test_rejects_invalid_or_mismatched_images(filename, content):
    with pytest.raises(ProductImageStorageError):
        normalize_product_image(filename, content)


def test_rejects_oversized_source_image():
    with pytest.raises(ProductImageStorageError):
        normalize_product_image(
            "photo.jpg",
            b"x" * (MAX_PRODUCT_IMAGE_BYTES + 1),
        )


def test_rejects_animated_webp():
    output = BytesIO()
    frames = [
        Image.new("RGB", (16, 16), "red"),
        Image.new("RGB", (16, 16), "blue"),
    ]
    frames[0].save(
        output,
        format="WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=100,
        loop=0,
    )

    with pytest.raises(ProductImageStorageError):
        normalize_product_image("animated.webp", output.getvalue())


def test_private_product_storage_save_read_delete(tmp_path):
    storage = PrivateProductImageStorage(tmp_path / "private")
    product_id = str(uuid4())
    image_id = str(uuid4())
    path = f"{product_id}/{image_id}.webp"
    content = make_image("WEBP")

    storage.save(path, content)

    target = storage.root / path
    assert storage.read(path) == content
    assert target.stat().st_mode & 0o777 == 0o600
    assert target.parent.stat().st_mode & 0o777 == 0o700

    storage.delete(path)
    assert not target.exists()


@pytest.mark.parametrize(
    "path",
    [
        "../outside.webp",
        "/etc/passwd",
        "not-a-uuid/image.webp",
        f"{uuid4()}/../../outside.webp",
        f"{uuid4()}/{uuid4()}.jpg",
    ],
)
def test_private_product_storage_rejects_unsafe_paths(tmp_path, path):
    with pytest.raises(ProductImageStorageError):
        PrivateProductImageStorage(tmp_path)._safe_path(path)


def test_private_product_storage_rejects_symlinked_product_directory(
    tmp_path,
):
    storage = PrivateProductImageStorage(tmp_path / "private")
    product_id = str(uuid4())
    image_id = str(uuid4())
    outside = tmp_path / "outside"
    outside.mkdir()
    storage.root.mkdir(parents=True)

    (storage.root / product_id).symlink_to(outside)

    with pytest.raises(ProductImageStorageError):
        storage.save(
            f"{product_id}/{image_id}.webp",
            make_image("WEBP"),
        )


class FakeBucket:
    def __init__(self):
        self.upload_calls = []
        self.download_result = b"RIFF\x00\x00\x00\x00WEBPpayload"
        self.remove_calls = []

    def upload(self, path, content, options):
        self.upload_calls.append((path, content, options))
        return {"Key": path}

    def download(self, path):
        return self.download_result

    def remove(self, paths):
        self.remove_calls.append(paths)
        return [{"name": path} for path in paths]


class FakeStorageClient:
    def __init__(self):
        self.bucket = FakeBucket()
        self.bucket_names = []

    def from_(self, name):
        self.bucket_names.append(name)
        return self.bucket


def test_supabase_product_storage_upload_download_delete():
    client = FakeStorageClient()
    storage = SupabaseProductImageStorage(client)
    path = f"{uuid4()}/{uuid4()}.webp"
    content = make_image("WEBP")

    storage.save(path, content)

    uploaded_path, uploaded_content, options = client.bucket.upload_calls[0]
    assert uploaded_path == path
    assert uploaded_content == content
    assert options["content-type"] == "image/webp"
    assert options["upsert"] == "false"

    assert storage.read(path) == client.bucket.download_result

    storage.delete(path)
    assert client.bucket.remove_calls == [[path]]


def test_supabase_storage_rejects_invalid_path_before_network_call():
    client = FakeStorageClient()
    storage = SupabaseProductImageStorage(client)

    with pytest.raises(ProductImageStorageError):
        storage.read("../outside.webp")

    assert client.bucket_names == []
