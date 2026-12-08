from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models.factory import FactoryWorkOrder
from services import factory_management as manager


@pytest.mark.parametrize('known_status, expected_done, expected_status', [
    ('connected', 1, 'in_progress'),
    ('not_connected', 0, 'pending'),
    (None, 0, 'pending'),
])
def test_patrol_counts_only_explicitly_connected_platforms(
        known_status, expected_done, expected_status):
    engine = create_engine('sqlite://')
    try:
        Base.metadata.create_all(engine)
        with sessionmaker(bind=engine)() as db:
            now = datetime(2026, 12, 8, 3, tzinfo=timezone.utc)
            analytics = {'platforms': [
                {'platform': 'douyin', 'metrics': {'followers': 100}},
                {'platform': 'kuaishou', 'status': known_status},
                {'platform': 'xiaohongshu', 'status': 'unavailable'},
                {'platform': 'bilibili'},
            ]}
            state = {'summary': {'target': 7}, 'alerts': []}
            day = now.astimezone(ZoneInfo('Asia/Shanghai')).date()
            for _ in range(2):
                manager.sync_work_orders(db, state, analytics, now)
                db.expire_all()
                order = db.get(FactoryWorkOrder, f'daily:{day}:analyst')
                assert order.evidence['done'] == expected_done
                assert order.evidence['required'] == 4
                assert order.status == expected_status
                assert order.evidence['checked_at'] == now.isoformat()
                publisher = db.get(FactoryWorkOrder, f'daily:{day}:publisher')
                assert publisher.evidence['done'] == 0
                assert publisher.status == 'pending'
            assert db.query(FactoryWorkOrder).filter_by(
                key=f'daily:{day}:analyst').count() == 1
    finally:
        engine.dispose()
