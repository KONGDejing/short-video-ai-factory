from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, null
from sqlalchemy.orm import sessionmaker
from database import Base
from models.factory import FactoryConfig, FactoryRun, FactoryItem, FactoryPublication, FactoryWorkOrder
from services import factory_daily_fallback as daily
from services import factory_owner_workflow as owner
from services import factory_service

NOW = datetime(2026, 12, 13, 1, tzinfo=timezone.utc)  # Sunday, 09:00 Shanghai.

@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine('sqlite:///' + str(tmp_path / 'db.sqlite'))
    Base.metadata.create_all(engine)
    monkeypatch.setattr(daily, 'STANDBY_MARKER', tmp_path / 'standby.json')
    with sessionmaker(bind=engine)() as session:
        session.add(FactoryConfig(id=1, owner_request_only=True, daily_fallback_enabled=True,
                                  platforms=list(owner.PLATFORMS)))
        session.commit()
        yield session
    engine.dispose()


def make_run(db, day='2026-12-13', **kwargs):
    r = FactoryRun(schedule_key=daily.PREFIX+day, target_count=1, active_slot=null(),
        settings_snapshot={'distribution_policy': owner.POLICY, 'daily_fallback_day': day,
                           'automatic_crosspost_authorized': True}, **kwargs)
    db.add(r); db.commit()
    return r


def test_weekend_one_persisted_jitter_and_no_duplicate(db, monkeypatch):
    config = db.get(FactoryConfig, 1)
    calls = []
    def start(session, **kw):
        calls.append(kw)
        return make_run(session, task_id='queued-task', heartbeat_at=daily.utc(NOW))
    monkeypatch.setattr(factory_service, 'start_run', start)
    first = daily.tick(db, config, NOW)
    order = db.get(FactoryWorkOrder, daily.PREFIX+'2026-12-13')
    due = order.due_at
    assert first['status'] == 'in_progress'
    assert -900 <= order.evidence['jitter_seconds'] <= 900
    daily.tick(db, config, NOW + timedelta(minutes=1))
    assert len(calls) == 1 and calls[0]['target_count'] == 1
    assert db.query(FactoryRun).count() == 1 and order.due_at == due


def test_exhausted_saturday_planning_does_not_block_sunday(db, monkeypatch):
    cfg = db.get(FactoryConfig, 1)
    saturday = NOW - timedelta(days=1)
    old = daily._order(db, cfg, saturday)
    old.evidence = {**old.evidence, 'production_retries': 2}
    make_run(db, day='2026-12-12', status='failed', error='有效选题0个')
    start = Mock(return_value=SimpleNamespace(id='sunday'))
    monkeypatch.setattr(factory_service, 'start_run', start)
    assert daily.tick(db, cfg, saturday)['status'] == 'blocked'
    assert not start.called
    failure = dict(old.evidence)
    # 00:01 Sunday in Shanghai, still Saturday UTC.
    assert daily.tick(db, cfg, NOW - timedelta(hours=8, minutes=59))['status'] == 'waiting'
    assert daily.tick(db, cfg, NOW)['status'] == 'in_progress'
    start.assert_called_once()
    assert start.call_args.kwargs['schedule_key'] == 'daily-fallback:2026-12-13'
    assert old.status == 'blocked' and old.evidence == failure


def test_pending_publication_from_prior_day_takes_priority(db, monkeypatch):
    cfg = db.get(FactoryConfig, 1)
    old = daily._order(db, cfg, NOW - timedelta(days=1))
    old.status = 'blocked'
    old.evidence = {**old.evidence, 'production_retries': 2}
    run = make_run(db, day='2026-12-12', status='failed')
    item = FactoryItem(run_id=run.id, position=0, status='completed')
    db.add(item)
    db.commit()
    publish = Mock(return_value={'status': 'in_progress'})
    monkeypatch.setattr(daily, '_publish', publish)
    daily.tick(db, cfg, NOW)
    publish.assert_called_once_with(db, old, item, NOW)
    assert db.query(FactoryWorkOrder).count() == 1


def test_disabled_and_migration_standby_never_start(db, monkeypatch):
    cfg = db.get(FactoryConfig, 1)
    start = Mock(); monkeypatch.setattr(factory_service, 'start_run', start)
    cfg.daily_fallback_enabled = False
    assert daily.tick(db, cfg, NOW)['status'] == 'disabled'
    cfg.daily_fallback_enabled = True
    daily.STANDBY_MARKER.write_text('{"mode":"standby"}')
    assert daily.tick(db, cfg, NOW)['status'] == 'disabled'
    assert not start.called


def test_owner_assignment_counts_but_failed_batch_can_fall_back(db, monkeypatch):
    cfg = db.get(FactoryConfig, 1)
    run = FactoryRun(status='running', created_at=daily.utc(NOW), trigger='manual', target_count=3)
    db.add(run); db.commit()
    start = Mock(); monkeypatch.setattr(factory_service, 'start_run', start)
    assert daily.tick(db, cfg, NOW)['status'] == 'owner_assigned'
    assert not start.called
    run.status, run.active_slot = 'failed', None
    db.commit()
    assert daily._today_covered(db, cfg, NOW) is None


def test_explicit_owner_order_suppresses_extra_video(db):
    db.add(FactoryWorkOrder(key='owner:today', kind='owner_production', owner='director', title='three',
        acceptance='two platforms', due_at=daily.utc(NOW), evidence={'day':'2026-12-13'}))
    db.commit()
    assert daily.tick(db, db.get(FactoryConfig, 1), NOW)['status'] == 'owner_assigned'
    assert not db.query(FactoryRun).count()


def test_authorization_is_scoped_and_hash_bound(db, tmp_path, monkeypatch):
    cfg = db.get(FactoryConfig, 1)
    daily._order(db, cfg, NOW)
    run = make_run(db, status='completed')
    file = tmp_path / 'master.mp4'; file.write_bytes(b'master')
    item = FactoryItem(run_id=run.id, position=0, status='completed', review={'approved':True},
        media={'publication_hold':'等待用户预览确认'},
        packages=[{'platform':p,'video_path':str(file)} for p in owner.PLATFORMS])
    db.add(item); db.flush(); owner.assign(db, run, '2026-12-13'); db.commit()
    from services import factory_montage
    monkeypatch.setattr(factory_montage, 'validate_publication_media', lambda m: None)
    daily.authorize_master(db, item)
    assert item.media['owner_preview_approval']['owner_previewed'] is False
    assert owner.require_approval(db, item, 'douyin')
    file.write_bytes(b'changed')
    with pytest.raises(ValueError, match='版本不一致'): owner.require_approval(db, item, 'kuaishou')
    cfg.daily_fallback_enabled = False
    with pytest.raises(ValueError, match='已停用'): owner.require_approval(db, item, 'douyin')
    cfg.daily_fallback_enabled = True
    item.media = {**item.media, 'publication_hold':'黑屏未修复'}
    with pytest.raises(ValueError, match='黑屏'): daily.authorize_master(db, item)
    run.schedule_key = 'manual'
    assert not daily.authorized(db, run)


def test_uncertain_submit_never_retried_other_platform_continues(db, monkeypatch):
    daily._order(db, db.get(FactoryConfig, 1), NOW)
    run = make_run(db, status='completed')
    item = FactoryItem(run_id=run.id, position=0, status='completed')
    db.add(item); db.flush()
    job = FactoryPublication(item_id=item.id, platform='douyin', action='publish', status='failed',
                             result={'submission_uncertain':True, 'message':'需核对'})
    db.add(job); db.commit()
    monkeypatch.setattr(daily, 'authorize_master', lambda *a: None)
    monkeypatch.setattr(daily.publishing, 'refresh_job', lambda db,j:j)
    begin = Mock(return_value=SimpleNamespace(status='queued', id='ks', result={}))
    monkeypatch.setattr(daily.publishing, 'begin_publication', begin)
    daily.tick(db, db.get(FactoryConfig,1), NOW)
    assert begin.call_count == 1
    assert begin.call_args.args[3] == 'kuaishou'


def test_cancelled_task_does_not_restart(db, monkeypatch):
    daily._order(db, db.get(FactoryConfig,1), NOW)
    make_run(db, status='cancelled', cancel_requested=True)
    start = Mock(); monkeypatch.setattr(factory_service, 'start_run', start)
    assert daily.tick(db, db.get(FactoryConfig,1), NOW)['status'] == 'cancelled'
    daily.tick(db, db.get(FactoryConfig,1), NOW)
    assert not start.called
