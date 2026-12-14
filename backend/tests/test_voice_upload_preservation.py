import asyncio
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

from fastapi import UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from database import Base
from routers import settings as route
from services import tts_service


def test_original_upload_is_private_and_deleted_with_sample(tmp_path, monkeypatch):
    root = tmp_path / 'checkout'
    storage = root / 'backend/storage/user'; storage.mkdir(parents=True)
    monkeypatch.setattr(route, '__file__', str(root / 'backend/routers/settings.py'))
    monkeypatch.setattr(route.settings, 'USER_DIR', storage)
    monkeypatch.setattr(route.settings, 'STORAGE_DIR', storage.parent)
    def normalize(src, dst):
        Path(dst).write_bytes(b'normalized-fixture')
    monkeypatch.setattr(route, 'normalize_reference_audio', normalize)
    engine = create_engine('sqlite:///' + str(tmp_path / 'test.db'))
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        data = asyncio.run(route.upload_voice_sample(UploadFile(filename='voice.wav',
            file=BytesIO(b'original-fixture')), 'voice', db))
        sample = data['sample']; original = Path(sample['original_path'])
        assert original.read_bytes() == b'original-fixture'
        assert not original.is_relative_to(storage.parent)
        assert original.stat().st_mode & 0o777 == 0o600
        assert Path(sample['path']).read_bytes() == b'normalized-fixture'
        route.delete_voice_sample(sample['id'], db)
        assert not original.exists() and not Path(sample['path']).exists()
    engine.dispose()


def test_upload_normalization_does_not_apply_blind_spectral_denoise(tmp_path, monkeypatch):
    dest = tmp_path / 'reference.wav'
    def run(command, **kwargs):
        dest.write_bytes(b'fixture')
        filt = command[command.index('-af') + 1]
        assert 'afftdn' not in filt and 'lowpass=f=7600' not in filt
        assert 'level=false' in filt
        return Mock(returncode=0)
    monkeypatch.setattr(tts_service.subprocess, 'run', run)
    assert tts_service.normalize_reference_audio('source.wav', str(dest)) is None
