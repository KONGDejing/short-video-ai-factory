"""Retiring paper scheduling must not replay or erase historical deliveries."""
from copy import deepcopy
from datetime import datetime
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models.factory import FactoryConfig, FactoryItem, FactoryPublication, FactoryRun, FactoryWorkOrder
from services import factory_service, factory_weekly_papers as weekly
from services.factory_editorial_policy import WEEKLY_PAPER_DAYS, WEEKLY_PAPER_TARGET


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def test_retired_weekly_schedule_never_creates_work_even_on_legacy_due_days(db, monkeypatch):
    config = FactoryConfig(schedule_enabled=True)
    db.add(config)
    db.commit()
    enqueue = Mock(side_effect=AssertionError('Retired paper schedule must never enqueue'))
    monkeypatch.setattr(factory_service, 'start_run', enqueue)
    for day in (9, 12, 16, 19):
        result = weekly.plan_weekly_papers(
            db, config, datetime(2026, 12, day, 12, tzinfo=ZoneInfo('Asia/Shanghai')))
        assert result['status'] == 'disabled'
        assert result['weekly_paper_target'] == 0
    assert WEEKLY_PAPER_TARGET == 0
    assert WEEKLY_PAPER_DAYS == ()
    assert db.query(FactoryWorkOrder).count() == 0
    assert db.query(FactoryRun).count() == 0
    enqueue.assert_not_called()


@pytest.mark.parametrize('run_status,order_status,publication_status', [
    ('completed', 'completed', 'submitted'),
    ('failed', 'blocked', 'failed'),
    ('cancelled', 'cancelled', 'submitted'),
])
def test_retirement_preserves_historical_work_and_official_receipts(
        db, monkeypatch, run_status, order_status, publication_status):
    config = FactoryConfig(schedule_enabled=True)
    run = FactoryRun(id='historical-paper', active_slot=None, status=run_status,
                     schedule_key='weekly-paper:2026-12-05',
                     settings_snapshot={'production_kind': 'weekly_papers', 'weekly_paper_target': 2})
    db.add_all([config, run])
    db.flush()
    item = FactoryItem(id='historical-paper-item', run_id=run.id, position=0, status='completed',
                       brief={'editor_id': 'producer2'}, media={'duration': 150, 'source_history': ['original-paper']})
    db.add(item)
    db.flush()
    order = FactoryWorkOrder(key='weekly-paper:2026-12-05', kind='weekly_paper', owner='producer2',
                             title='历史论文专题', acceptance='真实原文', status=order_status,
                             due_at=datetime(2026, 12, 5, 12), evidence={'run_id': run.id, 'done': 1})
    receipt = FactoryPublication(item_id=item.id, platform='kuaishou', action='publish',
                                 status=publication_status,
                                 result={'receipt_id': 'official-fixture',
                                         'submission_uncertain': publication_status == 'failed'})
    db.add_all([order, receipt])
    db.commit()
    tracked = [run, item, order, receipt]
    before = [{column.name: deepcopy(getattr(row, column.name)) for column in row.__table__.columns}
              for row in tracked]
    enqueue = Mock(side_effect=AssertionError('Old work cannot be replayed'))
    monkeypatch.setattr(factory_service, 'start_run', enqueue)
    weekly.plan_weekly_papers(db, config, datetime(2026, 12, 9, 12, tzinfo=ZoneInfo('Asia/Shanghai')))
    db.expire_all()
    after = [{column.name: deepcopy(getattr(row, column.name)) for column in row.__table__.columns}
             for row in tracked]
    assert after == before
    assert db.query(FactoryWorkOrder).count() == 1
    assert db.query(FactoryRun).count() == 1
    assert db.query(FactoryPublication).count() == 1
    enqueue.assert_not_called()


def test_legacy_explicit_paper_request_cannot_restore_the_retired_schedule(db, monkeypatch):
    from tasks.factory_tasks import produce_run
    db.add(FactoryConfig())
    db.commit()
    monkeypatch.setattr(factory_service, 'queue_available', lambda: True)
    monkeypatch.setattr(factory_service, 'ensure_memory_available', lambda: None)
    enqueue = Mock(side_effect=AssertionError('Explicit legacy request cannot enqueue'))
    monkeypatch.setattr(produce_run, 'delay', enqueue)
    with pytest.raises(ValueError):
        factory_service.start_run(db, target_count=1, production_kind='weekly_papers')
    enqueue.assert_not_called()
    assert db.query(FactoryRun).count() == 0
