import json

import pytest
from sqlalchemy import create_engine, null
from sqlalchemy.orm import Session

from config import settings
from database import Base
from models.factory import FactoryItem, FactoryPublication, FactoryRun
from services import factory_history_archive as archive
from services import factory_footage_history as footage
from services.factory_topic_history import topic_history, deterministic_check, TopicReuse


def test_history_survives_deletion_and_configuration_only_migration(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'STORAGE_DIR', tmp_path)
    monkeypatch.setattr(footage, 'CACHE', tmp_path / 'factory/footage-history')
    monkeypatch.setattr(footage, '_library_paths', lambda: {})
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine, tables=[x.__table__ for x in [FactoryRun, FactoryItem, FactoryPublication]])
    video = tmp_path / 'original.mp4'
    video.write_bytes(b'legacy original')
    digest = footage.file_sha256(video)
    with Session(engine) as db:
        db.add(FactoryRun(id='run', active_slot=null(), status='completed'))
        db.add(FactoryItem(id='work', run_id='run', position=0, status='completed',
            content={'title': '一次明确的新发布'}, media={'video_path': str(video), 'duration': 3}))
        db.add(FactoryPublication(item_id='work', action='publish', platform='douyin', status='submitted'))
        db.commit()
        # Simulate the tiny signature cache; no decoder required for this test.
        windows = [[0., 3.]]
        key = footage.hashlib.sha256(json.dumps([footage.VERSION, digest, windows], sort_keys=True).encode()).hexdigest()
        footage.CACHE.mkdir(parents=True)
        (footage.CACHE / (key + '.json')).write_text(json.dumps({
            'source_sha256': digest, 'windows': windows, 'signatures': [['123', '456']]}))
        assert archive.archive_history(db)['signatures'] == 1
        video.unlink()
        item = db.get(FactoryItem, 'work')
        item.media = {}
        db.commit()
        records = footage.history_records(db)
        assert records[0]['legacy_export']['sha256'] == digest
        assert footage.visual_history(records)[0].match([(123, 456)])
        assert footage.history_records(db, exclude={'work'}) == []
        # A new machine has no production DB rows, only the private JSON bundle.
        db.query(FactoryPublication).delete()
        db.query(FactoryItem).delete()
        db.query(FactoryRun).delete()
        db.commit()
        assert footage.visual_history(footage.history_records(db))[0].match([(123, 456)])
        with pytest.raises(TopicReuse):
            deterministic_check({'title': '一次明确的新发布'}, topic_history(db))
    engine.dispose()


def test_corrupt_archive_cannot_silently_disable_duplicate_checks(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'STORAGE_DIR', tmp_path)
    archive.archive_path().parent.mkdir(parents=True)
    archive.archive_path().write_text('{broken')
    with pytest.raises(ValueError):
        archive.read_history('footage')
