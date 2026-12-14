import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest

spec = importlib.util.spec_from_file_location('configuration_backup', Path(__file__).resolve().parents[2] / 'scripts/configuration_backup.py')
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


def test_snapshot_is_only_configuration_and_hashes(tmp_path):
    (tmp_path / 'backend').mkdir()
    (tmp_path / 'backend/.env').write_text('MODEL=example\n')
    with sqlite3.connect(tmp_path / 'backend/distill.db') as db:
        db.execute('CREATE TABLE factory_config(id INTEGER, publish_enabled INTEGER)')
        db.execute('INSERT INTO factory_config VALUES (1,1)')
        db.execute('CREATE TABLE factory_publications(id TEXT)')
        db.execute("INSERT INTO factory_publications VALUES ('old-job')")
    for rel in ['backend/storage/video.mp4', '.runtime/creator-connectors/douyin/profile/Cookies',
                'backend/storage/models/weights.bin', 'backend/storage/user/voice.wav']:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'excluded')
    stage = tmp_path / '.runtime/snapshot'
    manifest = backup.build_snapshot(tmp_path, stage)
    assert {r['path'] for r in manifest['files']} == {'backend/.env', 'database-settings.json'}
    assert json.loads((stage / 'database-settings.json').read_text()) == {
        'factory_config': [{'id': 1, 'publish_enabled': 1}]}


def test_import_uses_real_schema_defaults_and_standby(tmp_path):
    from sqlalchemy import create_engine
    from database import Base
    from models.factory import FactoryConfig, FactoryGrowthPlan, FactoryPublication, FactoryItem, FactoryRun
    from models.blogger import Blogger, BloggerWatch
    from models.user_profile import UserProfile
    path = tmp_path / 'fresh.db'
    engine = create_engine('sqlite:///' + str(path))
    Base.metadata.create_all(engine, tables=[m.__table__ for m in [
        FactoryConfig, FactoryGrowthPlan, FactoryPublication, FactoryItem, FactoryRun, Blogger, BloggerWatch, UserProfile]])
    # Start with a factory config produced by the ORM, as in an actual export.
    from sqlalchemy.orm import Session
    with Session(engine) as session:
        session.add(FactoryConfig(id=1, schedule_enabled=True, publish_enabled=True,
                                  daily_fallback_enabled=True))
        session.commit()
    rows = backup.settings_rows(path)
    rows.update(bloggers=[{'id': 'blogger', 'name': '对标账号', 'platform': 'douyin'}],
        blogger_watches=[{'blogger_id': 'blogger', 'enabled': 1, 'interval_seconds': 28800, 'daily_import_limit': 6}],
        factory_growth_plans=[{'id': 1, 'policy': '{}'}], user_profile=[{'id': 'user', 'voice_clone_enabled': 'true'}])
    with sqlite3.connect(path) as db:
        backup.apply_settings(db, rows)
        assert db.execute('SELECT schedule_enabled,publish_enabled,daily_fallback_enabled FROM factory_config').fetchone() == (0, 0, 0)
        assert db.execute('SELECT enabled,status FROM blogger_watches').fetchone() == (0, 'waiting')
        assert db.execute('SELECT voice_clone_enabled FROM user_profile').fetchone() == ('false',)
        db.execute("INSERT INTO factory_runs(id,active_slot,status,stage,target_count,completed_count,cancel_requested,settings_snapshot,sources,plan,report,llm_calls,input_tokens,output_tokens,created_at,heartbeat_at,trigger) VALUES('r',NULL,'completed','done',1,1,0,'{}','[]','{}','{}',0,0,0,'2026-01-01','2026-01-01','manual')")
        db.execute("INSERT INTO factory_items(id,run_id,position,status,brief,content,review,media,packages,revisions,created_at) VALUES('i','r',0,'completed','{}','{}','{}','{}','[]',0,'2026-01-01')")
        with pytest.raises(ValueError, match='已有生产记录'):
            backup.apply_settings(db, rows)
    engine.dispose()
