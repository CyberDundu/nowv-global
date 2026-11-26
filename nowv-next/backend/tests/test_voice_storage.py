import pytest

from app.services.voice_storage import (
    PrivateVoiceStorage,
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
