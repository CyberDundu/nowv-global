import pytest

from app.services.voice_storage import (
    MAX_VOICE_BYTES,
    PrivateVoiceStorage,
    SupabaseVoiceStorage,
    VoiceStorageError,
)


CONVERSATION_ID = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"


def test_save_read_and_delete_private_voice_file(tmp_path):
    storage = PrivateVoiceStorage(tmp_path / "private")
    path = storage.save(
        conversation_id=CONVERSATION_ID,
        mime_type="audio/webm",
        content=b"recorded audio",
    )

    target = storage.root / path
    assert target.read_bytes() == b"recorded audio"
    assert target.stat().st_mode & 0o777 == 0o600
    assert target.parent.stat().st_mode & 0o777 == 0o700
    assert storage.read(path) == b"recorded audio"

    storage.delete(path)
    assert not target.exists()


def test_rejects_path_traversal(tmp_path):
    storage = PrivateVoiceStorage(tmp_path / "private")
    with pytest.raises(VoiceStorageError):
        storage.read("../../secret")


def test_rejects_symlinked_audio_file(tmp_path):
    storage = PrivateVoiceStorage(tmp_path / "private")
    path = storage.save(
        conversation_id=CONVERSATION_ID,
        mime_type="audio/webm",
        content=b"recording",
    )
    target = storage.root / path
    outside = tmp_path / "outside"
    outside.write_bytes(b"private data")
    target.unlink()
    target.symlink_to(outside)

    with pytest.raises(VoiceStorageError):
        storage.read(path)


def test_rejects_symlinked_conversation_directory(tmp_path):
    storage = PrivateVoiceStorage(tmp_path / "private")
    storage.root.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "recording.webm").write_bytes(b"private data")

    directory = storage.root / CONVERSATION_ID
    directory.symlink_to(outside)

    with pytest.raises(VoiceStorageError):
        storage.read(f"{CONVERSATION_ID}/11111111-1111-4111-8111-111111111111.webm")


def test_rejects_unsupported_mime_and_oversized_content(tmp_path):
    storage = PrivateVoiceStorage(tmp_path / "private")

    with pytest.raises(VoiceStorageError):
        storage.save(
            conversation_id=CONVERSATION_ID,
            mime_type="text/plain",
            content=b"not audio",
        )

    with pytest.raises(VoiceStorageError):
        storage.save(
            conversation_id=CONVERSATION_ID,
            mime_type="audio/webm",
            content=b"x" * (10 * 1024 * 1024 + 1),
        )



class FakeSupabaseBucket:
    def __init__(self):
        self.objects = {}
        self.upload_calls = []
        self.download_calls = []
        self.remove_calls = []
        self.fail_upload = False
        self.fail_download = False
        self.fail_remove = False

    def upload(self, path, content, options):
        self.upload_calls.append((path, content, options))
        if self.fail_upload:
            raise RuntimeError("Upload failed.")
        if path in self.objects and options.get("upsert") == "false":
            raise RuntimeError("Object already exists.")
        self.objects[path] = content

    def download(self, path):
        self.download_calls.append(path)
        if self.fail_download:
            raise RuntimeError("Download failed.")
        if path not in self.objects:
            raise RuntimeError("Object not found.")
        return self.objects[path]

    def remove(self, paths):
        self.remove_calls.append(paths)
        if self.fail_remove:
            raise RuntimeError("Delete failed.")
        for path in paths:
            self.objects.pop(path, None)


class FakeSupabaseStorageAPI:
    def __init__(self):
        self.bucket = FakeSupabaseBucket()
        self.requested_bucket = None

    def from_(self, bucket_name):
        self.requested_bucket = bucket_name
        return self.bucket


class FakeSupabaseClient:
    def __init__(self):
        self.storage = FakeSupabaseStorageAPI()

    def from_(self, name):
        return self.storage.from_(name)


def test_supabase_voice_storage_save_read_and_delete():
    from app.services.voice_storage import SUPABASE_VOICE_BUCKET

    client = FakeSupabaseClient()
    storage = SupabaseVoiceStorage(client)

    path = storage.save(
        conversation_id=CONVERSATION_ID,
        mime_type="audio/webm",
        content=b"recorded audio",
    )

    assert path.startswith(f"{CONVERSATION_ID}/")
    assert path.endswith(".webm")
    assert client.storage.requested_bucket == SUPABASE_VOICE_BUCKET

    upload_path, upload_content, options = (
        client.storage.bucket.upload_calls[0]
    )
    assert upload_path == path
    assert upload_content == b"recorded audio"
    assert options == {
        "content-type": "audio/webm",
        "cache-control": "0",
        "upsert": "false",
    }

    assert storage.read(path) == b"recorded audio"

    storage.delete(path)
    assert client.storage.bucket.remove_calls == [[path]]
    assert path not in client.storage.bucket.objects


def test_supabase_voice_storage_rejects_invalid_paths():
    storage = SupabaseVoiceStorage(FakeSupabaseClient())

    with pytest.raises(VoiceStorageError):
        storage.read("../../secret")

    with pytest.raises(VoiceStorageError):
        storage.delete("../../secret")


def test_supabase_voice_storage_rejects_invalid_uploads():
    storage = SupabaseVoiceStorage(FakeSupabaseClient())

    with pytest.raises(VoiceStorageError):
        storage.save(
            conversation_id=CONVERSATION_ID,
            mime_type="text/plain",
            content=b"not audio",
        )

    with pytest.raises(VoiceStorageError):
        storage.save(
            conversation_id=CONVERSATION_ID,
            mime_type="audio/webm",
            content=b"x" * (MAX_VOICE_BYTES + 1),
        )


def test_supabase_voice_storage_wraps_provider_failures():
    client = FakeSupabaseClient()
    client.storage.bucket.fail_upload = True
    storage = SupabaseVoiceStorage(client)

    with pytest.raises(VoiceStorageError):
        storage.save(
            conversation_id=CONVERSATION_ID,
            mime_type="audio/webm",
            content=b"recorded audio",
        )
