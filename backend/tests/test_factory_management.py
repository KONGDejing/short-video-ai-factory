from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models.factory import FactoryAnalyticsSnapshot, FactoryGrowthPlan, FactoryWorkOrder
from services import factory_management as manager


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def snapshot(db, platform, count, at):
    row = FactoryAnalyticsSnapshot(platform=platform, status="connected", collected_at=at,
                                   data={"metrics": {"followers": count}})
    db.add(row); db.commit()
    return row


def test_late_platform_baseline_is_real_and_never_overwritten(db):
    now = datetime.utcnow()
    snapshot(db, "douyin", 57, now)
    plan = manager.initialize(db)
    assert plan.baselines["bilibili"]["followers"] is None
    snapshot(db, "bilibili", 19, now)
    manager.initialize(db)
    snapshot(db, "bilibili", 25, now + timedelta(hours=1))
    manager.initialize(db)
    assert plan.baselines["bilibili"]["followers"] == 19


def test_weekly_measurements_use_boundary_snapshots_not_latest_total(db):
    start = datetime(2026, 1, 1, 12)
    baseline = {"followers": 100, "observed_at": start.replace(tzinfo=timezone.utc).isoformat()}
    end = start + timedelta(weeks=1)
    snapshot(db, "douyin", 106, end - timedelta(minutes=15))
    snapshot(db, "douyin", 140, end + timedelta(days=1))
    result = manager.weekly_results(db, "douyin", baseline, now=end + timedelta(days=2))
    assert result[0]["growth_percent"] == 6
    assert result[0]["status"] == "met"
    assert result[1]["status"] == "not_due"


def test_missing_week_is_not_filled_with_zero_or_later_data(db):
    start = datetime(2026, 1, 1, 12)
    baseline = {"followers": 100, "observed_at": start.replace(tzinfo=timezone.utc).isoformat()}
    snapshot(db, "douyin", 120, start + timedelta(weeks=2, minutes=-10))
    result = manager.weekly_results(db, "douyin", baseline, now=start + timedelta(weeks=2))
    assert [r["status"] for r in result[:2]] == ["missing_data", "missing_data"]
    assert all(r["growth_percent"] is None for r in result)


def test_zero_baseline_is_recorded_but_percentage_is_undefined(db):
    start = datetime(2026, 1, 1, 12)
    baseline = {"followers": 0, "observed_at": start.replace(tzinfo=timezone.utc).isoformat()}
    snapshot(db, "bilibili", 2, start + timedelta(weeks=1, minutes=-5))
    result = manager.weekly_results(db, "bilibili", baseline, now=start + timedelta(weeks=1))
    assert result[0]["net_followers"] == 2
    assert result[0]["growth_percent"] is None
    assert manager.checkpoints(0) == []


def test_work_orders_are_durable_idempotent_and_keep_bilibili_separate(db):
    now = datetime.now(timezone.utc)
    analytics = {"platforms": [{"platform": p, "status": "not_connected"} for p in ("douyin", "xiaohongshu", "kuaishou", "bilibili")]}
    state = {"summary": {"target": 7, "fully_submitted_slots": 0}}
    manager.sync_work_orders(db, state, analytics, now)
    manager.sync_work_orders(db, state, analytics, now)
    daily = db.query(FactoryWorkOrder).filter_by(kind="daily").all()
    long = db.query(FactoryWorkOrder).filter_by(kind="bilibili").all()
    assert len(daily) == 10 and len(long) == 8
    assert all(r.status != "completed" for r in daily)
    assert all(r.status == "blocked" and r.evidence["seconds_range"] == [360, 600] for r in long)
    assert db.get(FactoryGrowthPlan, 1).policy["bilibili"]["weekly_count"] == 2
    policy = db.get(FactoryGrowthPlan, 1).policy
    assert policy["shorts_per_day"] == 7 and policy["max_short_submissions_per_day"] == 7
    assert policy["automated_platforms"] == ["douyin", "kuaishou", "xiaohongshu"]
    assert policy["platform_delivery_modes"]["kuaishou"] == "automated"
    assert policy["editor_quotas"] == {"producer": 3, "producer2": 2, "producer3": 2}
    assert policy["weekly_paper_target"] == 0 and policy["weekly_paper_weekdays"] == []
    assert all(order.evidence["required"] == policy["editor_quotas"][order.owner] for order in daily if order.owner in policy["editor_quotas"])


def test_existing_growth_plan_replaces_old_distribution_without_losing_baselines(db):
    plan = manager.initialize(db)
    baseline = dict(plan.baselines)
    plan.policy = {**plan.policy, "automated_platforms": ["douyin"],
                   "max_short_submissions_per_day": 6, "single_platform_per_original": True}
    db.commit()
    updated = manager.initialize(db)
    assert updated.baselines == baseline
    assert updated.policy["automated_platforms"] == ["douyin", "kuaishou", "xiaohongshu"]
    assert updated.policy["max_short_submissions_per_day"] == 7
    assert updated.policy["single_platform_per_original"] is True


def test_scorecards_do_not_invent_full_scores_when_evidence_is_missing(db):
    cards = manager.scorecards(db, {"platforms": []})
    assert len(cards) == 11
    assert all(c["total_score"] is None for c in cards)
    reviewer = next(c for c in cards if c["agent_id"] == "reviewer")
    assert reviewer["measured_weight"] == 0
    assert all(c["earned"] is None for c in reviewer["checks"])


def test_editor_work_orders_keep_two_required_when_only_one_is_assigned(db):
    from models.factory import FactoryItem, FactoryRun
    now = datetime.now(timezone.utc)
    run = FactoryRun(settings_snapshot={"target_duration_seconds": 150})
    db.add(run); db.flush()
    db.add(FactoryItem(run_id=run.id, position=0, status="completed", brief={"editor_id": "producer2"}, media={"duration": 150}))
    db.add(FactoryItem(run_id=run.id, position=1, status="deferred", brief={"editor_id": "producer2"}, media={"duration": 150}))
    db.commit()
    manager.sync_work_orders(db, {"summary": {"target": 7, "fully_submitted_slots": 0}}, {"platforms": []}, now)
    editor_orders = db.query(FactoryWorkOrder).filter(FactoryWorkOrder.kind == "daily", FactoryWorkOrder.owner.in_(["producer", "producer2", "producer3"])).all()
    assert len(editor_orders) == 3
    assert {row.owner: row.evidence['required'] for row in editor_orders} == {'producer':3,'producer2':2,'producer3':2}
    second_editor = next(row for row in editor_orders if row.owner == 'producer2')
    assert second_editor.evidence['done'] == 1
    assert second_editor.status == 'in_progress'


def test_incident_disposition_never_converts_failed_job_or_video_into_published(db, monkeypatch):
    from models.factory import FactoryItem, FactoryRun, FactoryPublication
    from services import factory_operations as operations
    monkeypatch.setattr(operations.factory_analytics, 'overview', lambda _: {'platforms': []})
    run = FactoryRun(status='partial', active_slot=None)
    db.add(run); db.flush()
    item = FactoryItem(run_id=run.id, position=0, status='failed', error='原始错误')
    db.add(item); db.flush()
    job = FactoryPublication(item_id=item.id, platform='kuaishou', action='publish', status='failed',
                             result={'submission_attempted': True, 'submission_uncertain': True})
    db.add(job); db.commit()
    key = 'issue:publication:' + job.id
    order = FactoryWorkOrder(key=key, kind='issue', owner='publisher', title='核对回执', acceptance='官方核对',
                             due_at=datetime.now(timezone.utc), status='completed', evidence={})
    db.add(order); db.commit()
    # A bare completed flag cannot silently dismiss a publication incident.
    assert len(operations.overview(db)['alerts']) == 2
    order.evidence = {'resolution': '已核对并停发旧版，转交重制', 'checked_at': datetime.now(timezone.utc).isoformat()}
    db.commit()
    state = operations.overview(db)
    assert len(state['alerts']) == 1 and len(state['resolved_issues']) == 1
    assert state['summary']['completed'] == state['summary']['fully_submitted_slots'] == 0
    assert item.status == job.status == 'failed' and job.result['submission_uncertain']


def test_incident_order_closes_only_after_real_150_second_completion(db):
    from models.factory import FactoryItem, FactoryRun
    now = datetime.now(timezone.utc)
    run = FactoryRun(status='partial', active_slot=None)
    db.add(run); db.flush()
    item = FactoryItem(run_id=run.id, position=0, status='failed')
    db.add(item); db.commit()
    key = 'issue:production:' + item.id
    state = {'summary': {'target': 10, 'fully_submitted_slots': 0}, 'alerts': [
        {'key': key, 'owner_id': 'producer2', 'message': '缺少素材', 'next_action': '补齐原始演示', 'item_id': item.id}]}
    metrics = {'platforms': []}
    manager.sync_work_orders(db, state, metrics, now)
    order = db.get(FactoryWorkOrder, key)
    assert order.owner == 'producer2' and order.status == 'blocked'
    item.status, item.media = 'completed', {'duration': 50}
    db.commit()
    manager.sync_work_orders(db, state, metrics, now)
    assert order.status == 'blocked'
    item.media = {'duration': 150}
    db.commit()
    manager.sync_work_orders(db, state, metrics, now)
    assert order.status == 'completed' and '150秒' in order.evidence['resolution']


def test_today_assignments_include_carried_delivery_and_exclude_cancelled_slots(db, monkeypatch):
    from models.factory import FactoryRun, FactoryItem, FactoryRelease
    from services import factory_operations as operations
    now = datetime(2026, 11, 11, 4, tzinfo=timezone.utc)
    run = FactoryRun(created_at=datetime(2026, 11, 10), status='completed', active_slot=None,
                     settings_snapshot={'target_duration_seconds': 150})
    db.add(run);db.flush()
    item = FactoryItem(run_id=run.id, position=0, created_at=datetime(2026, 11, 10), status='completed',
                       brief={'editor_id':'producer3','distribution':{'platform':'douyin','day':'2026-11-11'}},
                       media={'duration':140})
    db.add(item);db.flush()
    db.add_all([FactoryRelease(item_id=item.id, due_at=datetime(2026,11,11,2), status='manual_ready'),
                FactoryRelease(due_at=datetime(2026,11,11,3), status='cancelled')])
    db.commit()
    analytics={'platforms':[]}
    monkeypatch.setattr(operations.factory_analytics,'overview',lambda _:analytics)
    state=operations.overview(db,now=now)
    assert state['summary']['completed']==1 and state['summary']['target']==7
    assert state['summary']['publish_target']==4 and state['summary']['scheduled_slots']==1
    manager.sync_work_orders(db,{'summary':{'target':6,'fully_submitted_slots':0}},analytics,now)
    assert db.get(FactoryWorkOrder,'daily:2026-11-11:producer3').evidence['done']==1


def test_owner_demerit_is_durable_idempotent_and_distinct_from_task_completion(db):
    decision = manager.record_director_demerit(db, decision_id='owner-decision-1',
        reason='生产缺口未主动推进', now=datetime(2026, 1, 1))
    repeated = manager.record_director_demerit(db, decision_id='owner-decision-1', reason='重复提交')
    assert repeated.key == decision.key
    summary = manager.accountability(db)
    assert summary['demerit_count'] == 1
    assert summary['records'][0]['reason'] == '生产缺口未主动推进'
    # This history survives the daily task list's age window and cannot be
    # mistaken for completed production work or a new automatically issued penalty.
    assert manager.work_orders(db, now=datetime(2026, 2, 1)) == []
    assert manager.accountability(db)['demerit_count'] == 1
    assert decision.evidence['decision_source'] == 'explicit_owner_instruction'


def test_director_is_scored_on_accepted_due_work_instead_of_service_heartbeat(db):
    now = datetime.utcnow()
    for key, status, count in [('done', 'completed', 2), ('pending', 'pending', 0), ('false-complete', 'completed', 0)]:
        db.add(FactoryWorkOrder(key=key, kind='daily', owner='producer', title='真实交付', acceptance='2条',
            due_at=now-timedelta(minutes=1), status=status,
            evidence={'done':count, 'required':2, 'checked_at':now.isoformat()}))
    db.add(FactoryWorkOrder(key='future',kind='daily',owner='producer3',title='未到期任务',acceptance='2条',
        due_at=now+timedelta(hours=1),evidence={}))
    db.commit()
    card=next(c for c in manager.scorecards(db, {'platforms':[]}) if c['agent_id']=='director')
    check=card['checks'][0]
    assert check['name']=='团队任务交付验收'
    assert check['sample_count']==3 and check['earned']==6.7
    assert '巡检在线不计工作成果' in check['basis']
    assert card['total_score'] is None


def test_unassigned_editor_becomes_director_incident_and_is_not_counted_as_video(db, monkeypatch):
    from models.factory import FactoryConfig, FactoryItem, FactoryRun
    from services import factory_operations as operations
    from services.factory_editorial_policy import POLICY
    now=datetime(2026,11,17,4,tzinfo=timezone.utc)  # noon in Beijing
    db.add(FactoryConfig(id=1, daily_target=7))
    run=FactoryRun(target_count=7,status='partial',active_slot=None,created_at=datetime(2026,11,16,16,30),
        settings_snapshot={'distribution_policy':POLICY,'target_duration_seconds':150})
    db.add(run);db.flush()
    for index,owner in enumerate(['producer','producer','producer','producer2','producer2']):
        db.add(FactoryItem(run_id=run.id,position=index,status='failed',created_at=datetime(2026,11,16,17),
            brief={'editor_id':owner,'distribution':{'day':'2026-11-17'}}))
    db.commit()
    monkeypatch.setattr(operations.factory_analytics,'overview',lambda _:{'platforms':[]})
    state=operations.overview(db,now)
    gaps=[a for a in state['alerts'] if a.get('key','').startswith('issue:coverage:')]
    assert len(gaps)==1 and gaps[0]['editor_id']=='producer3' and gaps[0]['owner_id']=='director'
    manager.sync_work_orders(db,state,{'platforms':[]},now)
    incident=db.get(FactoryWorkOrder,'issue:coverage:2026-11-17:producer3')
    assert incident.status=='blocked'
    for position in (5,6):
        db.add(FactoryItem(run_id=run.id,position=position,status='planned',created_at=datetime(2026,11,17,4),
            brief={'editor_id':'producer3','distribution':{'day':'2026-11-17'}}))
    db.commit()
    state=operations.overview(db,now)
    manager.sync_work_orders(db,state,{'platforms':[]},now)
    assert incident.status=='completed' and '成片仍须单独验收' in incident.evidence['resolution']
    assert state['summary']['completed']==0


def test_growth_renews_each_shanghai_monday_without_rewriting_history(db):
    # Monday local midnight occurs on Sunday UTC.
    monday = datetime(2026, 12, 13, 16)
    snapshot(db, "kuaishou", 142, monday - timedelta(days=4))
    plan = manager.initialize(db)
    snapshot(db, "kuaishou", 157, monday + timedelta(hours=15))
    snapshot(db, "douyin", 167, monday + timedelta(hours=15))
    snapshot(db, "kuaishou", 169, monday + timedelta(days=3, hours=15))
    snapshot(db, "kuaishou", 175, monday + timedelta(days=6))
    now = (monday + timedelta(days=4)).replace(tzinfo=timezone.utc)
    current = manager.rolling_growth(db, "kuaishou", now)
    assert current["start"] == "2026-12-14" and current["end"] == "2026-12-20"
    assert (current["baseline"], current["minimum"], current["stretch"]) == (157, 165, 173)
    assert current["current"] == 169 and current["remaining"] == 0 and current["change"] == 12
    assert current["growth_percent"] == 7.64
    other = manager.rolling_growth(db, "douyin", now)
    assert (other["minimum"], other["stretch"], other["growth_percent"]) == (176, 184, None)
    next_week = manager.rolling_growth(db, "kuaishou", now + timedelta(days=3))
    assert next_week["baseline"] == 175 and next_week["change"] == 0
    assert next_week["history"][-1]["baseline"] == 157
    assert plan.baselines["kuaishou"]["followers"] == 142


def test_growth_never_invents_missing_week_or_zero_percentage(db):
    now = datetime(2026, 12, 14, 9, tzinfo=timezone.utc)
    snapshot(db, "douyin", 60, now.replace(tzinfo=None) - timedelta(days=8))
    assert manager.rolling_growth(db, "douyin", now)["minimum"] is None
    snapshot(db, "douyin", 0, now.replace(tzinfo=None))
    growth = manager.rolling_growth(db, "douyin", now)
    assert growth["current"] == 0 and growth["growth_percent"] is None
