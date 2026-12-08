from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, null
from sqlalchemy.orm import sessionmaker

from database import Base
from models.factory import FactoryItem, FactoryPublication, FactoryRun, FactoryWorkOrder
from services import factory_management as manager


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def make_item(db, tmp_path, platform='douyin', kind='daily', duration=150, mode=None):
    now = datetime.utcnow()
    run = FactoryRun(active_slot=null(), status='completed', created_at=now,
        settings_snapshot={'production_kind': kind, 'target_duration_seconds': 150})
    db.add(run)
    db.flush()
    route = {'platform': platform}
    if mode is not None:
        route['delivery_mode'] = mode
    item = FactoryItem(run_id=run.id, position=0, status='completed', created_at=now,
        brief={'editor_id': 'producer', 'distribution': route},
        content={'title': '已审核作品', 'editorial_review': {'approved': True}},
        review={'approved': True, 'score': 95}, packages=[],
        media={'duration': duration, 'quality': {'passed': True},
               'archive_path': str(tmp_path / (run.id + '.zip')),
               'local_cleanup': {'completed': True}, 'submission_revision': 2})
    db.add(item)
    db.flush()
    return item


def receipt(db, item, platform=None, evidence=None, action='publish'):
    platform = platform or item.brief['distribution']['platform']
    url = ('https://cp.kuaishou.com/article/manage/video' if platform == 'kuaishou'
           else 'https://creator.douyin.com/creator-micro/content/manage')
    if evidence is None:
        evidence = {'type': 'success_page', 'url': url, 'text': '发布成功'}
    job = FactoryPublication(item_id=item.id, platform=platform, action=action,
        status='submitted', result={'item_id': item.id, 'platform': platform,
        'submission_revision': 2, 'evidence': evidence})
    db.add(job)
    db.commit()
    return job


def publisher_check(db):
    return next(card for card in manager.scorecards(db, {'platforms': []})
                if card['agent_id'] == 'publisher')['checks'][0]


def daily_order(db):
    now = datetime.now(timezone.utc)
    manager.sync_work_orders(db, {'summary': {'target': 7}}, {'platforms': []}, now)
    day = now.astimezone(ZoneInfo('Asia/Shanghai')).date()
    return db.get(FactoryWorkOrder, f'daily:{day}:publisher')


@pytest.mark.parametrize('platform,evidence', [
    ('douyin', {'type': 'success_page',
        'url': 'https://creator.douyin.com/creator-micro/content/manage', 'text': '发布成功'}),
    ('kuaishou', {'type': 'success_page',
        'url': 'https://cp.kuaishou.com/article/manage/video', 'text': '发布成功'}),
    ('kuaishou', {'type': 'api_acceptance',
        'url': 'https://cp.kuaishou.com/rest/cp/works/v2/video/pc/submit',
        'success': True, 'code': 1}),
    ('kuaishou', {'type': 'api_receipt',
        'url': 'https://cp.kuaishou.com/rest/cp/works/v2/video/pc/submit',
        'success': True, 'video_id': 'official-video-123'}),
])
def test_official_receipt_counts_after_cleanup(db, tmp_path, platform, evidence):
    item = make_item(db, tmp_path, platform)
    receipt(db, item, evidence=evidence)
    check = publisher_check(db)
    assert check['sample_count'] == 1
    assert check['earned'] == 40
    order = daily_order(db)
    assert order.evidence['done'] == 1
    assert order.evidence['required'] == 7
    assert order.status == 'in_progress'


@pytest.mark.parametrize('fault', [
    'missing', 'fake_host', 'uncertain', 'prepare', 'failed',
    'wrong_item', 'wrong_platform', 'wrong_revision', 'missing_revision',
    'other_target', 'other_work', 'false_api',
])
def test_invalid_receipt_never_accepts_delivery(db, tmp_path, fault):
    item = make_item(db, tmp_path)
    if fault == 'other_work':
        other = make_item(db, tmp_path)
        other.status = 'failed'
        job = receipt(db, other)
    else:
        job = receipt(db, item, platform='kuaishou' if fault == 'other_target' else None,
                      action='prepare' if fault == 'prepare' else 'publish')
    result = dict(job.result)
    if fault == 'missing':
        result.pop('evidence')
    elif fault == 'fake_host':
        result['evidence'] = {'type': 'success_page',
            'url': 'https://creator.douyin.com.evil.example/manage', 'text': '发布成功'}
    elif fault == 'uncertain':
        result['submission_uncertain'] = True
    elif fault == 'failed':
        job.status = 'failed'
    elif fault == 'wrong_item':
        result['item_id'] = 'unrelated-work'
    elif fault == 'wrong_platform':
        result['platform'] = 'kuaishou'
    elif fault == 'wrong_revision':
        result['submission_revision'] = 1
    elif fault == 'missing_revision':
        result.pop('submission_revision')
    elif fault == 'false_api':
        result['evidence'] = {'type': 'api_receipt',
            'url': 'https://creator.douyin.com/creator-micro/content/manage',
            'success': False, 'video_id': 'not-accepted'}
    job.result = result
    db.commit()
    assert publisher_check(db)['earned'] == 0
    assert daily_order(db).evidence['done'] == 0


def test_distinct_jobs_count_one_work_and_old_receipt_is_retained(db, tmp_path):
    item = make_item(db, tmp_path)
    job = receipt(db, item)
    job.created_at = datetime.utcnow() - timedelta(days=8)
    db.commit()
    # Different platform and action respect the database unique constraint.
    receipt(db, item, platform='kuaishou')
    receipt(db, item, action='prepare')
    assert publisher_check(db)['sample_count'] == 1
    assert publisher_check(db)['earned'] == 40
    order = daily_order(db)
    assert order.evidence['done'] == 1
    assert order.evidence['required'] == 7


def test_manual_route_cannot_substitute_receipt_for_missing_package(db, tmp_path):
    item = make_item(db, tmp_path, mode='manual')
    receipt(db, item)
    assert publisher_check(db)['earned'] == 0
    assert daily_order(db).evidence['done'] == 0


@pytest.mark.parametrize('fault', ['missing_quality', 'failed_quality', 'unreviewed',
                                  'rejected', 'unfinished', 'held'])
def test_receipt_never_bypasses_quality_acceptance(db, tmp_path, fault):
    item = make_item(db, tmp_path)
    receipt(db, item)
    if fault == 'missing_quality':
        item.media = {k: v for k, v in item.media.items() if k != 'quality'}
    elif fault == 'failed_quality':
        item.media = {**item.media, 'quality': {'passed': False}}
    elif fault == 'unreviewed':
        item.review = {}
    elif fault == 'rejected':
        item.review = {'approved': False}
    elif fault == 'unfinished':
        item.status = 'failed'
    elif fault == 'held':
        item.media = {**item.media, 'publication_hold': '需重新验收'}
    db.commit()
    assert not manager._handoff_complete(item, db.query(FactoryPublication).all())
    assert daily_order(db).evidence['done'] == 0


def test_manual_complete_package_remains_a_delivery(db, tmp_path):
    from services.factory_handoff import HANDOFF_VERSION, build_handoff
    item = make_item(db, tmp_path, mode='manual')
    route = item.brief['distribution']
    content = {**item.content, 'sources': [{'url': 'https://example.org/source'}]}
    variant = {'platform': 'douyin', 'title': '已审核作品', 'caption': '真实来源介绍',
               'tags': ['科技']}
    handoff = build_handoff(content, variant, route)
    video, copy = tmp_path / 'delivery.mp4', tmp_path / 'copy.txt'
    video.write_bytes(b'test-media'); copy.write_text('已审核文案')
    item.packages = [{**variant, 'handoff_version': HANDOFF_VERSION,
                      'manual_handoff': handoff, 'path': str(video), 'copy_path': str(copy)}]
    db.commit()
    assert publisher_check(db)['earned'] == 40
    assert daily_order(db).evidence['done'] == 1
    video.unlink()
    assert publisher_check(db)['earned'] == 0


@pytest.mark.parametrize('kind,duration', [
    ('owner_longform', 150), ('owner_longform', 202), ('daily', 134), ('daily', 166),
])
def test_receipts_do_not_override_daily_scope_or_duration(db, tmp_path, kind, duration):
    item = make_item(db, tmp_path, kind=kind, duration=duration)
    receipt(db, item)
    order = daily_order(db)
    assert order.evidence['done'] == 0
    assert order.evidence['required'] == 7
    assert order.status == 'pending'


def test_removing_uncertainty_requires_valid_bound_evidence(db, tmp_path):
    item = make_item(db, tmp_path)
    job = receipt(db, item)
    job.result = {**job.result, 'submission_uncertain': True}
    db.commit()
    assert publisher_check(db)['earned'] == 0
    assert daily_order(db).evidence['done'] == 0
    job.result = {**job.result, 'submission_uncertain': False}
    db.commit()
    assert publisher_check(db)['earned'] == 40
    assert daily_order(db).evidence['done'] == 1
    item.media = {**item.media, 'submission_revision': 3}
    db.commit()
    assert publisher_check(db)['earned'] == 0
    assert daily_order(db).evidence['done'] == 0
