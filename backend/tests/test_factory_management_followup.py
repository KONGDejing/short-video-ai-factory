from datetime import datetime, timezone
from sqlalchemy import create_engine, null
from sqlalchemy.orm import sessionmaker
from database import Base
from models.factory import FactoryItem, FactoryPublication, FactoryRelease, FactoryRun, FactoryWorkOrder
from services.factory_management_followup import day_delivery, reconcile_daily_followup, planning_failure_alerts


def test_original_audio_compilation_counts_once_and_keeps_receipts_after_cleanup():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        at = datetime(2026, 12, 7, 2)
        for platform in ('douyin', 'kuaishou'):
            run = FactoryRun(active_slot=null(), status='completed', created_at=at,
                             settings_snapshot={'production_kind': 'owner_longform'})
            db.add(run); db.flush()
            item = FactoryItem(run_id=run.id, position=0, status='completed', created_at=at,
                content={'title': '真实原声合集'}, review={'approved': True},
                media={'duration': 202, 'fingerprint': 'same-reviewed-film', 'local_cleanup': {'completed': True}})
            db.add(item); db.flush()
            url = 'https://creator.douyin.com/creator-micro/content/manage' if platform == 'douyin' else 'https://cp.kuaishou.com/article/manage/video'
            db.add(FactoryPublication(item_id=item.id, platform=platform, action='publish', status='submitted', created_at=at,
                result={'evidence': {'type': 'success_page', 'url': url, 'text': '发布成功'}}))
        db.commit()
        report = day_delivery(db, '2026-12-07')
        assert report['reviewed_works'] == report['owner_requested_works'] == 1
        assert report['receipt_counts'] == {'douyin': 1, 'kuaishou': 1}
        job = db.query(FactoryPublication).filter_by(platform='kuaishou').one()
        job.result = {**job.result, 'submission_uncertain': True}; db.commit()
        assert day_delivery(db, '2026-12-07')['receipt_counts'] == {'douyin': 1}


def test_failed_single_slot_without_item_is_escalated_and_yesterday_is_not_falsely_completed():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 8, 3, tzinfo=timezone.utc)
    with sessionmaker(bind=engine)() as db:
        run = FactoryRun(active_slot=null(), target_count=1, status='failed', created_at=datetime(2026, 12, 6, 21),
            error='动态原片未取得', settings_snapshot={'production_kind': 'daily'})
        db.add(run); db.flush()
        order = FactoryWorkOrder(key='daily:2026-12-07:producer', kind='daily', owner='producer',
            title='制作', acceptance='实际成片', due_at=datetime(2026,12,6,21,45), evidence={'done':0,'required':4})
        db.add(order); db.commit()
        alerts = planning_failure_alerts(db, [run])
        assert len(alerts) == 1 and alerts[0]['run_id'] == run.id
        due = order.due_at
        reconcile_daily_followup(db, now)
        assert order.status == 'missed' and order.evidence['done'] == 0
        assert order.evidence['blocked_run_ids'] == [run.id] and order.evidence['manager'] == 'director'
        assert order.due_at == due and 'next_action' in order.evidence
        assert db.query(FactoryPublication).count() == 0
        reconcile_daily_followup(db, now)
        assert db.query(FactoryWorkOrder).count() == 1


def test_recovery_closes_only_after_every_required_current_receipt_and_preserves_cancellation():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 8, 9, tzinfo=timezone.utc)
    with sessionmaker(bind=engine)() as db:
        run = FactoryRun(active_slot=null(), status='completed',
                         settings_snapshot={'production_day': '2026-12-08'})
        db.add(run); db.flush()
        item = FactoryItem(run_id=run.id, position=0, status='completed',
                           review={'approved': True}, media={'submission_revision': 2})
        db.add(item); db.flush()
        slot = FactoryRelease(run_id=run.id, item_id=item.id, due_at=now.replace(tzinfo=None),
                              platforms=['douyin', 'kuaishou'], status='blocked')
        db.add(slot); db.flush()
        evidence = {'item_id': item.id, 'release_id': slot.id, 'blocker': '等待扫码'}
        orders = [FactoryWorkOrder(key='owner-recovery:' + name, kind='daily_recovery', owner='producer',
            title=name, acceptance='所有分配平台取得提交回执', due_at=slot.due_at,
            status=status, evidence={**evidence, **extra}) for name, status, extra in [
                ('waiting', 'blocked', {}), ('cancelled', 'cancelled', {}),
                ('archived', 'blocked', {'owner_archived_at': now.isoformat()})]]
        db.add_all(orders)
        jobs = []
        for platform, url in [('douyin', 'https://creator.douyin.com/creator-micro/content/manage'),
                              ('kuaishou', 'https://cp.kuaishou.com/article/manage/video')]:
            job = FactoryPublication(item_id=item.id, platform=platform, action='publish', status='submitted',
                result={'submission_revision': 2, 'evidence': {'type': 'success_page', 'url': url, 'text': '发布成功'}})
            db.add(job); jobs.append(job)
        db.commit()
        for invalid in [{'submission_uncertain': True}, {'submission_revision': 1},
                        {'item_id': 'another-item'}, {'evidence': {'type': 'success_page',
                         'url': 'https://example.com/manage', 'text': '发布成功'}}]:
            original = dict(jobs[1].result)
            jobs[1].result = {**original, **invalid}; db.commit()
            reconcile_daily_followup(db, now)
            assert orders[0].status == 'blocked'
            jobs[1].result = original; db.commit()
        jobs[1].status = 'running'; db.commit()
        reconcile_daily_followup(db, now)
        assert orders[0].status == 'blocked'
        jobs[1].status = 'submitted'; db.commit()
        reconcile_daily_followup(db, now)
        assert orders[0].status == 'completed'
        assert orders[0].evidence['receipt_ids'] == {j.platform: j.id for j in jobs}
        assert orders[0].evidence['blocker'] is None
        assert orders[1].status == 'cancelled' and orders[2].status == 'blocked'
        assert db.query(FactoryPublication).count() == 2
        reconcile_daily_followup(db, now)
        assert db.query(FactoryWorkOrder).count() == 3


def test_patrol_preserves_owner_disposition_and_still_reports_today_failure():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 8, 8, tzinfo=timezone.utc)
    with sessionmaker(bind=engine)() as db:
        for day in (7, 8):
            db.add(FactoryRun(active_slot=null(), target_count=1, status='failed',
                created_at=datetime(2026, 12, day, 1), error='缺少未使用的1080P原片',
                settings_snapshot={'production_kind': 'daily', 'production_day': f'2026-12-{day:02}'}))
        archived = FactoryWorkOrder(key='daily:2026-12-07:producer', kind='daily', owner='producer',
            title='昨日取消的制作', acceptance='实际成片', due_at=datetime(2026, 12, 6, 21, 45),
            status='cancelled', evidence={'done': 0, 'required': 4,
                'owner_archived_at': '2026-12-08T08:00:00+00:00', 'owner_archive_reason': '专注今天'})
        cancelled = FactoryWorkOrder(key='daily:2026-12-07:analyst', kind='daily', owner='analyst',
            title='昨日取消的统计', acceptance='真实数据', due_at=datetime(2026, 12, 7, 14, 25),
            status='cancelled', evidence={'done': 0, 'required': 2})
        today = FactoryWorkOrder(key='daily:2026-12-08:producer', kind='daily', owner='producer',
            title='今日制作', acceptance='实际成片', due_at=datetime(2026, 12, 7, 21, 45),
            status='pending', evidence={'done': 0, 'required': 4})
        db.add_all([archived, cancelled, today]); db.commit()
        before = dict(archived.evidence)
        for _ in range(2):
            reconcile_daily_followup(db, now)
        assert archived.status == cancelled.status == 'cancelled'
        assert archived.evidence == before
        assert cancelled.evidence == {'done': 0, 'required': 2}
        assert today.status == 'blocked' and today.evidence['blocked_run_ids']
        assert db.query(FactoryPublication).count() == 0
