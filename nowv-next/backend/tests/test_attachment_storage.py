import pytest

from app.services.attachment_storage import (
    ATTACHMENT_TYPES,
    AttachmentStorageError,
    PrivateAttachmentStorage,
    SupabaseAttachmentStorage,
    validate_attachment,
)


@pytest.mark.parametrize(
    ("filename", "content", "expected_kind"),
    [
        ("photo.jpg", b"\xff\xd8\xff" + b"image-data", "photo"),
        ("photo.png", b"\x89PNG\r\n\x1a\n" + b"image-data", "photo"),
        ("photo.webp", b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP", "photo"),
        ("photo.gif", b"GIF89a" + b"image-data", "photo"),
        ("clip.mp4", b"\x00\x00\x00\x18ftypisom" + b"video-data", "video"),
        ("clip.mov", b"\x00\x00\x00\x18ftypqt  " + b"video-data", "video"),
        ("clip.webm", b"\x1a\x45\xdf\xa3" + b"video-data", "video"),
        ("file.pdf", b"%PDF-1.7\nfile-data", "document"),
        ("file.txt", b"Hello, NowV", "document"),
        ("file.csv", b"name,price\nitem,10", "document"),
        ("file.docx", b"PK\x03\x04" + b"office-data", "document"),
        ("file.xlsx", b"PK\x03\x04" + b"office-data", "document"),
        ("file.pptx", b"PK\x03\x04" + b"office-data", "document"),
        (
            "file.doc",
            b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"office-data",
            "document",
        ),
        (
            "file.xls",
            b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"office-data",
            "document",
        ),
        (
            "file.ppt",
            b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"office-data",
            "document",
        ),
    ],
)
def test_validate_supported_attachment_formats(filename, content, expected_kind):
    result = validate_attachment(filename, content)

    assert result["kind"] == expected_kind
    assert result["mime_type"] == ATTACHMENT_TYPES[
        "." + filename.rsplit(".", 1)[1]
    ][0]
    assert result["size_bytes"] == len(content)


def test_filename_is_sanitized_and_directory_components_removed():
    result = validate_attachment(
        "../../supplier report?.PDF",
        b"%PDF-1.7\ncontent",
    )

    assert result["filename"] == "supplier report_.pdf"


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("malware.exe", b"not-an-image"),
        ("photo.jpg", b"%PDF-1.7\nnot-a-jpeg"),
        ("photo.png", b"not-a-png"),
        ("clip.mp4", b"not-a-video"),
        ("file.txt", b"\xff\xfe\x00"),
        ("file.txt", b"contains\x00null"),
        ("file.pdf", b""),
    ],
)
def test_rejects_unsupported_or_mismatched_content(filename, content):
    with pytest.raises(AttachmentStorageError):
        validate_attachment(filename, content)


def test_rejects_non_string_filename():
    with pytest.raises(AttachmentStorageError):
        validate_attachment(None, b"%PDF-1.7")


def test_private_storage_save_read_and_delete(tmp_path):
    storage = PrivateAttachmentStorage(tmp_path)
    conversation_id = "12345678-1234-5678-1234-567812345678"
    content = b"%PDF-1.7\nprivate document"

    storage_path, info = storage.save(
        conversation_id=conversation_id,
        filename="contract.pdf",
        content=content,
    )

    assert storage_path.startswith(conversation_id + "/")
    assert storage_path.endswith(".pdf")
    assert info["filename"] == "contract.pdf"
    assert info["mime_type"] == "application/pdf"
    assert info["kind"] == "document"
    assert storage.read(storage_path) == content

    stored_file = storage.root / storage_path
    assert stored_file.stat().st_mode & 0o777 == 0o600
    assert stored_file.parent.stat().st_mode & 0o777 == 0o700

    storage.delete(storage_path)
    assert not stored_file.exists()


def test_storage_rejects_invalid_conversation_id(tmp_path):
    storage = PrivateAttachmentStorage(tmp_path)

    with pytest.raises(AttachmentStorageError):
        storage.save(
            conversation_id="../outside",
            filename="file.pdf",
            content=b"%PDF-1.7",
        )


@pytest.mark.parametrize(
    "storage_path",
    [
        "../outside.pdf",
        "/etc/passwd",
        "not-a-uuid/file.pdf",
        "12345678-1234-5678-1234-567812345678/../../outside.pdf",
        "12345678-1234-5678-1234-567812345678/file.exe",
    ],
)
def test_storage_rejects_unsafe_paths(tmp_path, storage_path):
    with pytest.raises(AttachmentStorageError):
        PrivateAttachmentStorage._safe_path(storage_path)


def test_storage_rejects_symlinked_conversation_directory(tmp_path):
    storage = PrivateAttachmentStorage(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()

    conversation_id = "12345678-1234-5678-1234-567812345678"
    storage.root.mkdir(parents=True)
    (storage.root / conversation_id).symlink_to(outside)

    with pytest.raises(AttachmentStorageError):
        storage.save(
            conversation_id=conversation_id,
            filename="file.pdf",
            content=b"%PDF-1.7\ncontent",
        )


class FakeAttachmentBucket:
    def __init__(self):
        self.upload_calls = []
        self.download_result = b"%PDF-1.7\\nprivate document"
        self.remove_calls = []

    def upload(self, path, content, options):
        self.upload_calls.append((path, content, options))

    def download(self, path):
        return self.download_result

    def remove(self, paths):
        self.remove_calls.append(paths)


class FakeAttachmentStorage:
    def __init__(self):
        self.bucket = FakeAttachmentBucket()
        self.bucket_names = []

    def from_(self, name):
        self.bucket_names.append(name)
        return self.bucket


class FakeAttachmentSupabaseClient:
    def __init__(self):
        self.storage = FakeAttachmentStorage()

    def from_(self, name):
        return self.storage.from_(name)


def test_supabase_attachment_storage_save_read_delete():
    client = FakeAttachmentSupabaseClient()
    storage = SupabaseAttachmentStorage(client)
    conversation_id = "12345678-1234-5678-1234-567812345678"
    content = b"%PDF-1.7\\nprivate document"

    path, info = storage.save(
        conversation_id=conversation_id,
        filename="contract.pdf",
        content=content,
    )

    assert path.startswith(conversation_id + "/")
    assert path.endswith(".pdf")
    assert info["mime_type"] == "application/pdf"
    assert info["kind"] == "document"

    uploaded_path, uploaded_content, options = (
        client.storage.bucket.upload_calls[0]
    )
    assert uploaded_path == path
    assert uploaded_content == content
    assert options["content-type"] == "application/pdf"
    assert options["upsert"] == "false"
    assert client.storage.bucket_names == [
        "nowv-message-attachments"
    ]

    assert storage.read(path) == content

    storage.delete(path)
    assert client.storage.bucket.remove_calls == [[path]]


@pytest.mark.parametrize(
    "path",
    [
        "../outside.pdf",
        "/etc/passwd",
        "not-a-uuid/file.pdf",
        "12345678-1234-5678-1234-567812345678/../../outside.pdf",
        "12345678-1234-5678-1234-567812345678/file.exe",
    ],
)
def test_supabase_attachment_storage_rejects_unsafe_paths(path):
    client = FakeAttachmentSupabaseClient()
    storage = SupabaseAttachmentStorage(client)

    with pytest.raises(AttachmentStorageError):
        storage.read(path)

    assert client.storage.bucket_names == []


def test_supabase_attachment_storage_rejects_invalid_download_size():
    client = FakeAttachmentSupabaseClient()
    client.storage.bucket.download_result = b""
    storage = SupabaseAttachmentStorage(client)
    path = (
        "12345678-1234-5678-1234-567812345678/"
        "12345678-1234-5678-1234-567812345678.pdf"
    )

    with pytest.raises(AttachmentStorageError):
        storage.read(path)
