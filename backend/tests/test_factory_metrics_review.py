from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models.factory import FactoryAnalyticsSnapshot, FactoryWorkMetricsSnapshot, FactoryRun, FactoryItem, FactoryPublication
from services import factory_analytics as analytics, factory_resources
from services.factory_dashboard_metrics import normalize_works
from services.factory_work_metrics import match_works, overview as work_overview

NOW = datetime(2026, 12, 10, 2, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    monkeypatch.setattr(analytics, 'ROOT', tmp_path)
    monkeypatch.setattr(factory_resources, 'memory_state', lambda: {'blocked': False})
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def observation():
    return {'status': 'connected', 'metrics': {'followers': 42},
            'work_review': {'status': 'connected', 'works': []}}


def test_review_runs_once_per_three_days_including_restarts(db, monkeypatch):
    capture = Mock(side_effect=lambda _: observation())
    monkeypatch.setattr(analytics, 'capture', capture)
    analytics.collect_due(db, NOW)
    assert capture.call_count == 2
    for delay in (timedelta(minutes=30), timedelta(days=1), timedelta(days=3, seconds=-1)):
        analytics.collect_due(db, NOW + delay)
    assert capture.call_count == 2
    analytics.collect_due(db, NOW + timedelta(days=3))
    assert capture.call_count == 4
    assert {call.args[0] for call in capture.call_args_list} == {'douyin', 'kuaishou'}


def test_failure_preserves_good_values_and_does_not_retry_each_patrol(db, monkeypatch):
    for platform in ('douyin', 'kuaishou'):
        analytics.save_review(db, platform, observation(), collected_at=NOW - timedelta(days=3))
    capture = Mock(side_effect=ValueError('private response must not be stored'))
    monkeypatch.setattr(analytics, 'capture', capture)
    analytics.collect_due(db, NOW)
    analytics.collect_due(db, NOW + timedelta(hours=1))
    assert capture.call_count == 2
    for row in analytics.overview(db)['platforms']:
        assert row['status'] == 'stale' and row['metrics']['followers'] == 42
        assert row['next_check_at'] == (NOW + timedelta(days=3)).isoformat()
    assert all('private response' not in str(row.data) for row in db.query(FactoryAnalyticsSnapshot))


def test_crash_reservation_prevents_restart_browser_loop(db, monkeypatch):
    class Interrupted(BaseException):
        pass
    capture = Mock(side_effect=Interrupted)
    monkeypatch.setattr(analytics, 'capture', capture)
    with pytest.raises(Interrupted):
        analytics.collect_due(db, NOW)
    assert db.query(FactoryAnalyticsSnapshot).one().status == 'checking'
    capture.side_effect = lambda _: observation()
    analytics.collect_due(db, NOW + timedelta(minutes=1))
    assert [call.args[0] for call in capture.call_args_list] == ['douyin', 'kuaishou']


def test_standby_and_memory_block_do_not_open_accounts(db, monkeypatch, tmp_path):
    capture = Mock()
    monkeypatch.setattr(analytics, 'capture', capture)
    marker = tmp_path / '.runtime/migration-restored.json'
    marker.parent.mkdir()
    marker.write_text('{"mode":"standby"}')
    analytics.collect_due(db, NOW)
    marker.unlink()
    monkeypatch.setattr(factory_resources, 'memory_state', lambda: {'blocked': True})
    analytics.collect_due(db, NOW)
    capture.assert_not_called()
    assert db.query(FactoryAnalyticsSnapshot).count() == 0


def test_publication_defers_just_its_platform(db, monkeypatch):
    run = FactoryRun(); db.add(run); db.flush()
    item = FactoryItem(run_id=run.id, position=0); db.add(item); db.flush()
    db.add(FactoryPublication(item_id=item.id, platform='douyin', action='publish', status='running'))
    db.commit()
    capture = Mock(side_effect=lambda _: observation())
    monkeypatch.setattr(analytics, 'capture', capture)
    analytics.collect_due(db, NOW)
    assert [call.args[0] for call in capture.call_args_list] == ['kuaishou']


def test_observed_official_metrics_keep_missing_attribution_null():
    ks = {'result': 1, 'data': {'list': [{'workId': 'work', 'title': '航母',
        'uploadTime': int(NOW.timestamp() * 1000), 'playCount': 0, 'likeCount': 2, 'commentCount': 1}]}}
    [work] = normalize_works('kuaishou', ks)
    assert work['views'] == 0 and work['new_followers'] is None
    dy = {'status_code': 0, 'items': [{'id': 'work', 'description': '航母',
        'create_time': str(int(NOW.timestamp())), 'metrics': {'view_count': '909',
        'subscribe_count': '1', 'completion_rate': '0.25'}}]}
    [work] = normalize_works('douyin', dy)
    assert (work['views'], work['new_followers'], work['completion_rate']) == (909, 1, 25)


@pytest.mark.parametrize('platform,payload', [('douyin', {'status_code': False, 'items': []}),
    ('douyin', {'status_code': 0, 'aweme_list': []}), ('kuaishou', {'result': 1}),
    ('kuaishou', {'result': 1, 'data': {'list': [{'title': 'malformed'}]}})])
def test_rejected_or_changed_schema_is_not_empty_success(platform, payload):
    with pytest.raises(ValueError):
        normalize_works(platform, payload)


def test_combined_caption_matches_unique_receipt_without_partial_title_guess(db):
    run = FactoryRun(); db.add(run); db.flush()
    item = FactoryItem(run_id=run.id, position=0, content={'title': '航母'},
        packages=[{'platform': 'kuaishou', 'title': '航母', 'caption': '看真实新进展 内容由AI生成 #国防'}])
    db.add(item); db.flush()
    db.add(FactoryPublication(item_id=item.id, platform='kuaishou', action='publish', status='submitted',
        created_at=NOW.replace(tzinfo=None), result={'evidence': {'type': 'api_acceptance',
        'success': True, 'code': 1, 'url': 'https://cp.kuaishou.com/rest/cp/works/v2/video/pc/submit'}}))
    db.commit()
    work = {'platform_work_id': 'work', 'title': '航母\n看真实新进展 内容由AI生成 #国防',
            'published_at': NOW.isoformat(), 'views': 30}
    [matched] = match_works(db, 'kuaishou', [work], NOW)
    assert matched['item_id'] == item.id
    assert match_works(db, 'kuaishou', [{**work, 'title': '其他视频 ' + work['title']}], NOW) == []
    analytics.save_review(db, 'kuaishou', {'status': 'connected', 'metrics': {'followers': 42},
        'work_review': {'status': 'connected', 'works': [work]}}, collected_at=NOW)
    assert db.query(FactoryWorkMetricsSnapshot).one().data['works'][0]['views'] == 30
    # Data from the logged-in official dashboard does not depend on unrelated OAuth config.
    assert next(p for p in work_overview(db)['platforms'] if p['platform'] == 'kuaishou')['status'] in {'connected', 'stale'}


def test_review_reports_a_safe_failure_reason_without_revisiting(db, monkeypatch):
    capture = Mock(side_effect=TimeoutError('private page detail'))
    monkeypatch.setattr(analytics, 'capture', capture)
    analytics.collect_due(db, NOW)
    analytics.collect_due(db, NOW + timedelta(hours=71))
    assert capture.call_count == 2
    for row in analytics.overview(db)['platforms']:
        assert '连接超时' in row['message'] and 'private' not in row['message']
