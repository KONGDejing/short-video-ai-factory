from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models.factory import FactoryConfig, FactoryRun, FactoryItem, FactoryPublication
from services import factory_owner_workflow as owner


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f'sqlite:///{tmp_path / "test.db"}')
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        session.add(FactoryConfig(id=1, owner_request_only=True))
        session.commit()
        yield session
    engine.dispose()


def preview(db, tmp_path):
    run = FactoryRun(active_slot=None, status='completed', target_count=1,
                     settings_snapshot={'distribution_policy': owner.POLICY})
    db.add(run); db.flush()
    run.active_slot = None
    path = tmp_path / 'master.mp4'; path.write_bytes(b'approved-master')
    item = FactoryItem(run_id=run.id, position=0, status='completed',
        brief={'editor_id': 'producer'}, review={'approved': True},
        media={'duration': 150, 'publication_hold': '等待用户预览确认'},
        packages=[{'platform': p, 'video_path': str(path)} for p in owner.PLATFORMS])
    db.add(item); db.flush(); owner.assign(db, run, '2026-12-09'); db.commit()
    return run, item, path


def test_preview_requires_user_approval_for_each_platform(db, tmp_path):
    _, item, _ = preview(db, tmp_path)
    for platform in owner.PLATFORMS:
        with pytest.raises(ValueError, match='用户预览确认'):
            owner.require_approval(db, item, platform)
    digest = owner.master_hash(item)
    owner.approve_preview(db, item, expected_sha256=digest)
    assert not item.media['publication_hold']
    for platform in owner.PLATFORMS:
        assert owner.require_approval(db, item, platform)


def test_changed_file_or_different_platform_master_invalidates_approval(db, tmp_path):
    _, item, path = preview(db, tmp_path)
    owner.approve_preview(db, item, expected_sha256=owner.master_hash(item))
    path.write_bytes(b'new-unreviewed-version')
    with pytest.raises(ValueError, match='版本不一致'):
        owner.require_approval(db, item, 'douyin')
    other = tmp_path / 'different.mp4'; other.write_bytes(b'other')
    item.packages = [item.packages[0], {'platform': 'kuaishou', 'video_path': str(other)}]
    with pytest.raises(ValueError, match='内容不同'):
        owner.master_hash(item)


def test_approved_same_item_can_crosspost_and_cleanup_waits_for_both(db, tmp_path, monkeypatch):
    from services.factory_distribution import guard_publication
    from services import factory_media_cleanup as cleanup
    run, item, _ = preview(db, tmp_path)
    owner.approve_preview(db, item, expected_sha256=owner.master_hash(item))
    first = FactoryPublication(item_id=item.id, platform='douyin', action='publish', status='submitted')
    db.add(first); db.commit()
    assert guard_publication(db, item, 'kuaishou', 'prepare', now=datetime.now(timezone.utc))['policy'] == owner.POLICY
    monkeypatch.setattr(cleanup, '_receipt', lambda j, i: j.status == 'submitted')
    jobs = {item.id: [first]}
    assert cleanup._required_receipts([item], {run.id: run}, jobs, {item.id: []}, None) == {}
    jobs[item.id].append(SimpleNamespace(id='ks-receipt', platform='kuaishou', action='publish', status='submitted', result={}))
    assert cleanup._required_receipts([item], {run.id: run}, jobs, {item.id: []}, None)


def test_scheduling_and_synthetic_daily_orders_stop(db, monkeypatch):
    from services.factory_schedule import tick, plan_slots
    from models.factory import FactoryRelease
    from services.factory_management import sync_work_orders
    from services import factory_breaking_news
    cfg = db.get(FactoryConfig, 1)
    cfg.schedule_enabled = cfg.publish_enabled = cfg.production_on_release_clock = True
    db.commit()  # Even stale switches cannot override the explicit owner mode.
    assert tick(db, cfg)['production']['status'] == 'waiting_owner_request'
    plan_slots(db, cfg, datetime.now(timezone.utc))
    assert db.query(FactoryRelease).count() == 0
    assert factory_breaking_news.dispatch(db, cfg, datetime.now(timezone.utc)) is None
    assert factory_breaking_news.overview(db)['enabled'] is False
    sync_work_orders(db, {}, {}, datetime.now(timezone.utc))
    assert db.query(FactoryRun).count() == 0


def test_start_requires_explicit_count_and_manual_trigger(db):
    from services.factory_service import start_run
    for kwargs in ({}, {'target_count': 2, 'trigger': 'release_clock'}):
        with pytest.raises(ValueError, match='明确本次制作数量'):
            start_run(db, **kwargs)


def test_stale_approval_and_unrelated_hold_are_not_cleared(db, tmp_path):
    _, item, _ = preview(db, tmp_path)
    with pytest.raises(ValueError, match='成片已经变化'):
        owner.approve_preview(db, item, expected_sha256='old')
    item.media = {**item.media, 'publication_hold': '画面来源待补齐'}
    owner.approve_preview(db, item, expected_sha256=owner.master_hash(item))
    assert item.media['publication_hold'] == '画面来源待补齐'


def test_douyin_title_revision_only_accepts_authorized_bytes_after_withdrawal(db, tmp_path):
    from services.factory_branding import file_sha256
    from services.creator_connector import REPLACEMENT_MANAGE_PAGES
    _, item, master = preview(db, tmp_path)
    old_hash = owner.master_hash(item)
    owner.approve_preview(db, item, expected_sha256=old_hash)
    revised = tmp_path / 'revised.mp4'
    revised.write_bytes(b'title-visible-from-frame-zero')
    item.packages = [{**item.packages[0], 'video_path': str(revised)}, item.packages[1]]
    proof = dict(type='official_removal', visibility='removed', item_id=item.id, old_receipt_id='old',
                 platform='douyin', title='原作', checked_at='2026-12-14', url=REPLACEMENT_MANAGE_PAGES['douyin'])
    auth = dict(kind='embedded_title', confirmation='上传首帧修正版', original_sha256=old_hash,
                replacement_sha256=file_sha256(revised), submission_revision=1, official_withdrawal=proof)
    item.media = {**item.media, 'platform_submission_revisions': {'douyin': 1},
                  'cover_replacements': {'douyin': {'authorization': auth}}}
    assert owner.require_approval(db, item, 'douyin')
    with pytest.raises(ValueError):
        owner.require_approval(db, item, 'kuaishou')
    proof['item_id'] = 'different'
    with pytest.raises(ValueError):
        owner.require_approval(db, item, 'douyin')
    proof['item_id'] = item.id
    revised.write_bytes(b'changed again')
    with pytest.raises(ValueError):
        owner.require_approval(db, item, 'douyin')
